"""Le `.bat` de l'invité (R6) : ses octets partout, son exécution réelle sous Windows (D-A)."""

from __future__ import annotations

import base64
import difflib
import errno
import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from contextlib import nullcontext
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from doubles.fake_server import compile_windows_client, plan_windows_client
from doubles.launcher_check import (
    CODE_REFUSED, DelayedBody, StartService, compile_observable_client, observable_client,
    LEGACY_OBJECT, load_legacy_generator,
    legacy_start_status, run_embedded_check as _run_embedded_check, start_status,
)
from doubles.waiting import WAIT_S
from service import guest_launcher
from service.guest_launcher import (
    CLIENT_SETTLE_S,
    CLIENT_START_S,
    FILE_MARK,
    JOIN_MARK,
    MAX_LAUNCHER_BYTES,
    MAX_LINE_BYTES,
    LAUNCHER_CODE_CHARS,
    MOD_MARK,
    PREVIOUS_SUFFIX,
    LauncherRefused,
    build_launcher,
    is_usable_address,
    launcher_code,
)
from service.preflight import MOD_ID, MOD_SRC, mod_fingerprint, steam_from_registry
from service.rules import GUEST_WAIT_MAX_S
from service.servers import gen_secret

ADDRESS = "192.168.1.20"
PASSWORD = "0123abcdef"
INVITATION = {
    "side": "B",
    "lobby_id": "a" * 32,
    "token": "b" * 32,
    "ready_url": f"http://{ADDRESS}:18765/" + "b" * 32 + "/ready",
    "status_url": f"http://{ADDRESS}:18765/" + "b" * 32 + "/start",
    "go_timeout_s": 120,
    "go_poll_s": 1,
    "go_request_timeout_s": 5,
    "guest_wait_s": 900,
}

# Independent phase-4 context: adding the new ninth key here must fail generation.
LEGACY_INVITATION = {
    "side": "B", "lobby_id": "a" * 32, "token": "b" * 32,
    "ready_url": f"http://{ADDRESS}:18765/" + "b" * 32 + "/ready",
    "status_url": f"http://{ADDRESS}:18765/" + "b" * 32 + "/start",
    "go_timeout_s": 120, "go_poll_s": .25, "go_request_timeout_s": 2,
}


@pytest.fixture
def legacy_generator():
    return load_legacy_generator()


def frozen_legacy_launcher(generator, invitation, origin, check):
    """Prepare loopback data once; retain every emitted script byte from the git object.

    The historical generator refuses loopback invitation hosts, so the existing
    harness routes only WAIT's URL data before freezing the file and its code.
    """
    from types import SimpleNamespace

    assert set(invitation) == set(LEGACY_INVITATION) and len(invitation) == 8
    emitted = generator.build_launcher(ADDRESS, 17271, PASSWORD, MOD_SRC,
                                       check=check, invitation=invitation)
    assert emitted == generator.build_launcher(ADDRESS, 17271, PASSWORD, MOD_SRC,
                                               check=check, invitation=invitation)
    frozen = StartService.launcher(SimpleNamespace(origin=origin), emitted)
    expected = generator.POWERSHELL if check else generator.POWERSHELL_DIRECT
    for raw in (emitted, frozen):
        script = raw.split(b"::PZDUEL-SCRIPT\r\n", 1)[1].split(b"::PZDUEL-DATA\r\n", 1)[0]
        assert script == expected.replace("\n", "\r\n").encode("ascii") + b"\r\n"
    before, after = lines_of(emitted), lines_of(frozen)
    assert len(before) == len(after)
    assert [a for a, b in zip(before, after) if a != b] == [
        next(line for line in before if line.startswith(b"::PZDUEL-WAIT "))]
    context = context_of(frozen)
    assert set(context) == set(LEGACY_INVITATION)
    assert context == {**invitation, **{
        key: origin + urlsplit(invitation[key]).path for key in ("ready_url", "status_url")}}
    return frozen


@pytest.mark.parametrize("check", [False, True])
def test_p11_historical_generator_provenance_and_emitted_script(
    legacy_generator, monkeypatch, check,
):
    def forbidden(*args, **kwargs):
        pytest.fail("Compatibility bytes must never use the current generator")

    monkeypatch.setattr(guest_launcher, "build_launcher", forbidden)
    assert legacy_generator.__file__ == LEGACY_OBJECT
    assert legacy_generator.build_launcher.__code__.co_filename == LEGACY_OBJECT
    assert legacy_generator is not guest_launcher
    frozen = frozen_legacy_launcher(legacy_generator, LEGACY_INVITATION,
                                    "http://127.0.0.1:18765", check)
    assert legacy_generator.launcher_code(frozen) == hashlib.sha256(frozen).hexdigest()[:16]
    assert (b"function Test-Code" in frozen) is check
    assert b"deadline_expired" not in frozen and b"guest_wait_s" not in frozen


@pytest.mark.parametrize("failure", ["missing-history", "different-source"])
def test_p11_historical_generator_has_no_fallback(monkeypatch, failure):
    def read_object(command, **options):
        assert command == ["git", "show", LEGACY_OBJECT]
        if failure == "missing-history":
            raise subprocess.CalledProcessError(128, command)
        return subprocess.CompletedProcess(command, 0, stdout=b"raise RuntimeError('wrong source')")

    monkeypatch.setattr("doubles.launcher_check.subprocess.run", read_object)
    error, message = ((RuntimeError, "Required launcher history unavailable.*full-history checkout")
                      if failure == "missing-history" else (AssertionError, "source digest mismatch"))
    with pytest.raises(error, match=message):
        load_legacy_generator()


def invitation_at(address):
    return {
        **INVITATION,
        **{key: INVITATION[key].replace(ADDRESS, address)
           for key in ("ready_url", "status_url")},
    }


def context_of(launcher):
    line, = [line for line in lines_of(launcher) if line.startswith(b"::PZDUEL-WAIT ")]
    return json.loads(base64.b64decode(line.split(b" ")[1], validate=True))


# AC33, mot pour mot.
HOSTILE_PASSWORDS = (
    "100%",
    "a&b",
    "a^b",
    "a!b",
    'a"b',
    "a b",
    "%PATH%",
    "a|b>c",
    "pässwörd",
    "x&echo pwned>pwned.txt",
)
CRLF = b"\r\n"
HEX_DRAWS = 200


def run_embedded_check(launcher, typed, folder, *, service=None, **options):
    # Child PowerShell does not inherit the Python socket guard. Keep the actual
    # script/HTTP/install/launch flow, substituting only the readiness URLs; JOIN stays unchanged.
    if service is None:
        with StartService() as local:
            return run_embedded_check(launcher, typed, folder, service=local, **options)
    return _run_embedded_check(launcher, typed, folder, service=service, **options)


@pytest.fixture
def port(runtime):
    return runtime["ports"]["B"]["game"]


@pytest.fixture
def launcher(port):
    """Le lanceur à code (P9F18 : une option). Tout test qui parle du code le prend ici."""
    return build_launcher(ADDRESS, port, PASSWORD, MOD_SRC, check=True, invitation=INVITATION)


@pytest.fixture
def direct(port):
    """Le lanceur par défaut (P9F18) : sans code, il ne demande rien."""
    return build_launcher(ADDRESS, port, PASSWORD, MOD_SRC, invitation=INVITATION)


def lines_of(launcher: bytes) -> list[bytes]:
    assert launcher.endswith(CRLF)
    return launcher[: -len(CRLF)].split(CRLF)


def unpack_mod(launcher: bytes, target: Path) -> int:
    """Refait le mod à partir du `.bat`, comme son PowerShell, et rend le compte annoncé."""
    lines = [line.decode("ascii") for line in lines_of(launcher)]
    start = next(i for i, line in enumerate(lines) if line.startswith(MOD_MARK))
    announced = int(lines[start].split()[1])
    entries: list[tuple[str, str, list[str]]] = []
    for line in lines[start + 1 :]:
        if line.startswith(FILE_MARK):
            _, digest, name = line.split(" ")
            entries.append((digest, base64.b64decode(name).decode("utf-8"), []))
        else:
            entries[-1][2].append(line)
    assert [name for _, name, _ in entries] == sorted(name for _, name, _ in entries)
    for digest, name, chunks in entries:
        content = base64.b64decode("".join(chunks), validate=True)
        assert hashlib.sha256(content).hexdigest() == digest
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return announced


def alter_payload(launcher: bytes) -> bytes:
    """Change un caractère du contenu d'un fichier : le base64 reste valide."""
    lines = lines_of(launcher)
    first = next(i for i, line in enumerate(lines) if line.startswith(FILE_MARK.encode())) + 1
    replacement = b"B" if lines[first][:1] != b"B" else b"C"
    lines[first] = replacement + lines[first][1:]
    return CRLF.join(lines) + CRLF


# AC30 : les octets -------------------------------------------------------------------------


def test_launcher_is_ascii_with_only_crlf_line_ends(launcher):
    assert launcher.isascii()
    assert launcher.count(b"\n") == launcher.count(CRLF)
    assert launcher.count(b"\r") == launcher.count(CRLF)


def test_launcher_respects_line_and_size_limits(launcher):
    assert max(map(len, lines_of(launcher))) <= MAX_LINE_BYTES == 8000
    assert len(launcher) < MAX_LAUNCHER_BYTES == 256 * 1024


def test_two_generations_are_identical(launcher, port):
    assert build_launcher(ADDRESS, port, PASSWORD, MOD_SRC, check=True, invitation=INVITATION) == launcher


@pytest.mark.parametrize("check", [False, True])
def test_p7_context_is_inert_complete_and_independent_of_generation_time(port, monkeypatch, check):
    monkeypatch.setattr(time, "time", lambda: 1000)
    monkeypatch.setattr(time, "monotonic", lambda: 1000)
    first = build_launcher(ADDRESS, port, PASSWORD, MOD_SRC, invitation=INVITATION, check=check)
    monkeypatch.setattr(time, "time", lambda: 1030)
    monkeypatch.setattr(time, "monotonic", lambda: 1030)
    second = build_launcher(ADDRESS, port, PASSWORD, MOD_SRC,
                            invitation=dict(reversed(list(INVITATION.items()))), check=check)
    assert first == second
    assert context_of(first) == INVITATION
    assert "deadline" not in context_of(first) and "deadline_expired" not in context_of(first)
    # Service deadline fields are validator data. No generation-time deadline or guest
    # wall-clock comparison belongs in the embedded script (including split-name tricks).
    script = CRLF.join(script_of(first)).decode("ascii")
    assert "deadline_expired" in script
    assert not re.search(r"(?i)DateTime(?:Offset)?|Get-Date|ToUnixTime|FromUnixTime", script)
    assert not re.search(r"(?i)\$(?:\w*deadline\w*|endKey)\s*=", script)
    assert INVITATION["token"].encode() not in first
    assert INVITATION["ready_url"].encode() not in first
    assert launcher_code(first) == hashlib.sha256(first).hexdigest()[:16]
    assert max(map(len, lines_of(first))) <= 8000
    assert len(first) < 262144


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("key,value", [
    ("side", "A"), ("lobby_id", "c" * 32), ("token", "d" * 32),
    ("origin", f"http://{ADDRESS}:18766"),
    ("origin", "http://DUEL.Example.net:18766"),
    ("go_timeout_s", 12), ("go_poll_s", 0.25), ("go_request_timeout_s", 2),
    ("guest_wait_s", 0.05), ("guest_wait_s", GUEST_WAIT_MAX_S),
])
def test_p7_each_invitation_input_changes_bytes_and_code(port, check, key, value):
    context = dict(INVITATION)
    address = ADDRESS
    if key == "origin":
        address = urlsplit(value).hostname
        for field in ("ready_url", "status_url"):
            context[field] = context[field].replace(f"http://{ADDRESS}:18765", value)
    else:
        context[key] = value
        if key == "token":
            for field in ("ready_url", "status_url"):
                context[field] = context[field].replace(INVITATION["token"], value)
    first = build_launcher(ADDRESS, port, PASSWORD, MOD_SRC, invitation=INVITATION, check=check)
    second = build_launcher(address, port, PASSWORD, MOD_SRC, invitation=context, check=check)
    assert context_of(second) == context
    assert second != first
    assert launcher_code(second) != launcher_code(first)
    assert script_of(second) == script_of(first)


@pytest.mark.parametrize("check", [False, True])
def test_p7_mod_changes_bytes_and_code_in_both_modes(port, tmp_path, check):
    mod = tmp_path / "mod"
    mod.mkdir()
    (mod / "file").write_bytes(b"first")
    first = build_launcher(ADDRESS, port, PASSWORD, mod, invitation=INVITATION, check=check)
    (mod / "file").write_bytes(b"second")
    second = build_launcher(ADDRESS, port, PASSWORD, mod, invitation=INVITATION, check=check)
    assert second != first and launcher_code(second) != launcher_code(first)
    assert context_of(second) == context_of(first) == INVITATION
    assert unpack_mod(second, tmp_path / "unpacked") == 1
    assert (tmp_path / "unpacked" / "file").read_bytes() == b"second"


def test_p7_context_is_required(port):
    with pytest.raises(TypeError):
        build_launcher(ADDRESS, port, PASSWORD, MOD_SRC)


@pytest.mark.parametrize("key", list(INVITATION))
def test_p7_context_fields_are_required(port, key):
    context = dict(INVITATION)
    del context[key]
    with pytest.raises(LauncherRefused):
        build_launcher(ADDRESS, port, PASSWORD, MOD_SRC, invitation=context)


@pytest.mark.parametrize("key,value", [
    ("side", "C"), ("side", None), ("lobby_id", ""), ("token", "bad secret&"),
    ("lobby_id", "x\n::PZDUEL-MOD 0"), ("ready_url", "https://example.net/ready"),
    ("ready_url", "http://user:password@example.net:80/ready"),
    ("ready_url", INVITATION["ready_url"] + "?secret=value"),
    ("status_url", INVITATION["status_url"].replace("18765", "18766")),
    ("status_url", INVITATION["status_url"].replace("b" * 32, "c" * 32)),
    ("status_url", INVITATION["ready_url"]),
    *[(key, value) for key in ("go_timeout_s", "go_poll_s", "go_request_timeout_s")
      for value in (0, -1, True, "secret", None, float("nan"), float("inf"), 10 ** 400)],
])
def test_p7_invalid_context_is_refused_without_echo(port, key, value):
    with pytest.raises(LauncherRefused) as refused:
        build_launcher(ADDRESS, port, PASSWORD, MOD_SRC, invitation={**INVITATION, key: value})
    assert str(refused.value) == "launcher refused: invalid invitation context"


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("host", ["192.168.1.21", "other.example.net", "127.0.0.1", "localhost"])
@pytest.mark.parametrize("routes", [("ready_url",), ("status_url",), ("ready_url", "status_url")])
def test_p7_readiness_host_must_match_join(port, check, host, routes):
    context = dict(INVITATION)
    for key in routes:
        context[key] = context[key].replace(ADDRESS, host)
    with pytest.raises(LauncherRefused) as refused:
        build_launcher(ADDRESS, port, PASSWORD, MOD_SRC, invitation=context, check=check)
    assert str(refused.value) == guest_launcher.INVITATION_REFUSED


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("address,host", [
    ("DUEL.Example.net", "duel.example.net"),
    ("duel.example.net.", "DUEL.Example.net"),
    ("duel.example.net", "DUEL.Example.net."),
])
def test_p7_readiness_host_accepts_equivalent_dns_spelling(port, check, address, host):
    context = invitation_at(host)
    launcher = build_launcher(address, port, PASSWORD, MOD_SRC, invitation=context, check=check)
    assert context_of(launcher) == context


@pytest.mark.parametrize("context", [None, {}, [], {**INVITATION, "deadline": 1000}])
def test_p7_missing_or_extra_context_is_refused(port, context):
    with pytest.raises(LauncherRefused):
        build_launcher(ADDRESS, port, PASSWORD, MOD_SRC, invitation=context)


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("budget", [0.05, 900, GUEST_WAIT_MAX_S])
def test_p8_guest_budget_is_saved_deterministically(port, check, budget):
    context = {**INVITATION, "guest_wait_s": budget}
    first = build_launcher(ADDRESS, port, PASSWORD, MOD_SRC, invitation=context, check=check)
    second = build_launcher(ADDRESS, port, PASSWORD, MOD_SRC,
                            invitation=dict(reversed(list(context.items()))), check=check)
    assert first == second
    assert context_of(first) == context
    assert context == {**INVITATION, "guest_wait_s": budget}
    assert launcher_code(first) == hashlib.sha256(first).hexdigest()[:16]


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("value", [
    0, -1, GUEST_WAIT_MAX_S + 0.01, True, False, None, "900", "budget-secret&", float("nan"),
    float("inf"), -float("inf"), 10 ** 400,
])
def test_p8_invalid_guest_budget_is_refused_without_echo(port, check, value):
    with pytest.raises(LauncherRefused) as refused:
        build_launcher(ADDRESS, port, PASSWORD, MOD_SRC,
                       invitation={**INVITATION, "guest_wait_s": value}, check=check)
    assert str(refused.value) == guest_launcher.INVITATION_REFUSED


def test_generation_ignores_where_the_mod_lies(launcher, port, tmp_path):
    copy = tmp_path / "elsewhere" / "copy"
    shutil.copytree(MOD_SRC, copy)
    assert build_launcher(ADDRESS, port, PASSWORD, copy, check=True, invitation=INVITATION) == launcher


def test_payload_rebuilds_the_exact_mod(launcher, tmp_path):
    announced = unpack_mod(launcher, tmp_path)
    assert announced == sum(path.is_file() for path in MOD_SRC.rglob("*"))
    assert mod_fingerprint(tmp_path) == mod_fingerprint(MOD_SRC)


def test_payload_carries_any_relative_name(port, tmp_path):
    mod = tmp_path / "mod"
    (mod / "dossier é").mkdir(parents=True)
    (mod / "dossier é" / "fichier vide.txt").write_bytes(b"")
    (mod / "binaire").write_bytes(bytes(range(256)))

    launcher = build_launcher(ADDRESS, port, PASSWORD, mod, invitation=INVITATION)

    assert launcher.isascii()
    assert unpack_mod(launcher, tmp_path / "out") == 2
    assert mod_fingerprint(tmp_path / "out") == mod_fingerprint(mod)


def test_a_long_file_is_cut_under_the_line_limit(port, tmp_path):
    mod = tmp_path / "mod"
    mod.mkdir()
    (mod / "gros").write_bytes(b"\xff" * (MAX_LINE_BYTES * 2))

    launcher = build_launcher(ADDRESS, port, PASSWORD, mod, invitation=INVITATION)

    assert max(map(len, lines_of(launcher))) <= MAX_LINE_BYTES
    assert unpack_mod(launcher, tmp_path / "out") == 1


def test_oversized_mod_is_refused(port, tmp_path):
    mod = tmp_path / "mod"
    mod.mkdir()
    (mod / "gros").write_bytes(b"\0" * MAX_LAUNCHER_BYTES)
    with pytest.raises(LauncherRefused):
        build_launcher(ADDRESS, port, PASSWORD, mod, invitation=INVITATION)


def test_password_too_long_for_a_line_is_refused(port):
    with pytest.raises(LauncherRefused):
        build_launcher(ADDRESS, port, "a" * MAX_LINE_BYTES, MOD_SRC, invitation=INVITATION)


@pytest.mark.parametrize(
    "make", [lambda path: None, lambda path: path.mkdir()], ids=["absent", "vide"]
)
def test_mod_without_files_is_refused(port, tmp_path, make):
    folder = tmp_path / "mod"
    make(folder)
    with pytest.raises(LauncherRefused):
        build_launcher(ADDRESS, port, PASSWORD, folder, invitation=INVITATION)


# Le format que lit `cmd`, puis PowerShell ---------------------------------------------------


def batch_header(launcher: bytes) -> list[bytes]:
    lines = lines_of(launcher)
    return lines[: lines.index(guest_launcher.SCRIPT_MARK.encode())]


def test_batch_records_its_own_path_without_delayed_expansion(launcher):
    header = batch_header(launcher)
    assert b'set "PZDUEL_SELF=%~f0"' in header
    assert any(b"DisableDelayedExpansion" in line for line in header)
    assert not any(b"EnableDelayedExpansion" in line for line in header)


def test_batch_pauses_on_failure_and_returns_the_code(launcher):
    header = batch_header(launcher)
    assert b'if not "%PZDUEL_CODE%"=="0" pause' in header
    assert header[-1] == b"exit /b %PZDUEL_CODE%"


def test_batch_never_finds_powershell_in_the_current_folder(launcher):
    (call,) = [line for line in batch_header(launcher) if b"powershell.exe" in line]
    assert call.startswith(b'"%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" ')
    assert b"-EncodedCommand" not in call
    assert call.count(b'"') == 4


def test_script_text_is_the_same_for_every_duel(launcher, port):
    other = build_launcher("example.org", port + 1, "autre", MOD_SRC, check=True,
                           invitation=invitation_at("example.org"))
    head = launcher[: launcher.index(JOIN_MARK.encode())]
    assert other[: other.index(JOIN_MARK.encode())] == head
    assert PASSWORD.encode() not in head


def test_values_travel_on_one_data_line_only(launcher, port):
    assert launcher.count(PASSWORD.encode()) == 1
    assert f"{JOIN_MARK} {ADDRESS} {port} {PASSWORD}".encode() in lines_of(launcher)


def test_script_asks_the_client_for_the_specified_arguments(launcher):
    assert b"'-nosteam +connect ' + $Join[1] + ':' + $Join[2] + ' +password ' + $Join[3]" in launcher


def test_script_messages_are_english_ascii():
    assert guest_launcher.POWERSHELL.isascii()
    assert guest_launcher.BATCH.isascii()


def test_markers_stand_alone_for_powershell(launcher):
    """L'en-tête les cite dans une ligne plus longue : seule la ligne exacte compte."""
    lines = lines_of(launcher)
    for mark in (guest_launcher.SCRIPT_MARK, guest_launcher.DATA_MARK):
        assert lines.count(mark.encode()) == 1


# Le code de vérification --------------------------------------------------------------------


def test_code_is_the_start_of_the_sha256_of_the_whole_file(launcher):
    assert launcher_code(launcher) == hashlib.sha256(launcher).hexdigest()[:LAUNCHER_CODE_CHARS]
    assert f"$CodeChars = {LAUNCHER_CODE_CHARS}\n" in guest_launcher.POWERSHELL


def test_code_is_64_bits():
    """P19F6 : 48 bits laissaient un faux fichier à quelques heures de GPU."""
    assert LAUNCHER_CODE_CHARS * 4 == 64
    assert len(launcher_code(b"x")) == 16


def test_code_is_stable_over_two_generations_and_follows_each_input(launcher, port, tmp_path):
    mod = tmp_path / "mod"
    shutil.copytree(MOD_SRC, mod)
    code = launcher_code(launcher)
    assert launcher_code(build_launcher(ADDRESS, port, PASSWORD, mod, check=True, invitation=INVITATION)) == code

    (mod / "ajout.txt").write_bytes(b"x")
    others = (
        build_launcher("192.168.1.21", port, PASSWORD, MOD_SRC, check=True,
                       invitation=invitation_at("192.168.1.21")),
        build_launcher(ADDRESS, port + 1, PASSWORD, MOD_SRC, check=True, invitation=INVITATION),
        build_launcher(ADDRESS, port, PASSWORD + "0", MOD_SRC, check=True, invitation=INVITATION),
        build_launcher(ADDRESS, port, PASSWORD, mod, check=True, invitation=INVITATION),
    )
    assert code not in map(launcher_code, others)


@pytest.mark.parametrize("where", [0, 0.5, -3], ids=["en-tete", "milieu", "fin"])
def test_any_changed_byte_changes_the_code(launcher, where):
    index = int(len(launcher) * where) if where >= 0 else where
    changed = bytearray(launcher)
    changed[index] ^= 1
    assert launcher_code(bytes(changed)) != launcher_code(launcher)


def test_code_is_not_in_the_file_and_shows_no_secret(launcher):
    code = launcher_code(launcher)
    assert code.encode() not in launcher
    assert PASSWORD not in code


def test_batch_asks_the_code_with_no_default_before_powershell(launcher):
    header = batch_header(launcher)
    (ask,) = [i for i, line in enumerate(header) if line.startswith(b"set /p ")]
    call = next(i for i, line in enumerate(header) if b"powershell.exe" in line)
    assert header[ask - 1] == b'set "PZDUEL_TYPED="'
    assert header[ask].startswith(b'set /p "PZDUEL_TYPED=')
    assert ask < call


def test_cmd_never_expands_what_the_guest_types(launcher):
    assert b"%PZDUEL_TYPED%" not in launcher
    assert b"!PZDUEL_TYPED!" not in launcher


def test_check_runs_before_anything_is_looked_for_or_written():
    script = guest_launcher.POWERSHELL
    check = script.index("if (-not (Test-Code $env:PZDUEL_SELF $env:PZDUEL_TYPED))")
    assert check < script.index("$client = Find-Client")
    assert check < script.index("Write-Mod $Lines $data $staged")


def test_launcher_never_shows_the_code_it_computes():
    """L'invité doit saisir ce que l'hôte lit, pas recopier ce que le fichier affiche."""
    body = guest_launcher.POWERSHELL.split("function Test-Code")[1].split("function ")[0]
    assert "Write-" not in body


def test_launcher_says_trusted_network_and_only_protection(launcher):
    text = b" ".join(batch_header(launcher))
    assert b"trusted network" in text
    assert b"only protection" in text
    assert b"certutil -hashfile" in text


POLICY_PROBE = (
    "powershell.exe", "-NoProfile", "-Command", "Get-ExecutionPolicy -List | Out-String"
)


def assert_policy_only_on_the_process_line(launcher: bytes) -> None:
    """Preuve statique : la seule politique est le drapeau du processus `powershell`.

    PowerShell ignore la casse : `set-executionpolicy`, `$env:PSExecutionPolicyPreference` ou une
    clé `...\\ExecutionPolicy` du registre contiennent tous `executionpolicy`, en un mot.
    """
    lowered = launcher.lower()
    assert lowered.count(b"executionpolicy") == 1, "une politique s'ajoute au drapeau du processus"
    (call,) = [line for line in batch_header(launcher) if b"powershell.exe" in line]
    flags, command = call.split(b" -Command ", 1)
    assert flags.endswith(b" -ExecutionPolicy Bypass")
    assert b"executionpolicy" not in command.lower()
    assert b"set-executionpolicy" not in lowered


def execution_policies() -> bytes:
    """Sonde le runner ; s'il ne répond pas, cette moitié est sautée, motif à l'appui."""
    try:
        done = subprocess.run(POLICY_PROBE, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        pytest.skip(f"sonde de politique d'exécution impossible : {error!r}")
    if done.returncode != 0:
        lines = done.stderr.decode("utf-8", "replace").strip().splitlines()
        first = lines[0] if lines else "<stderr vide>"
        pytest.skip(f"sonde de politique d'exécution refusée (code {done.returncode}) : {first}")
    return done.stdout


def test_execution_policy_stays_a_process_flag(launcher):
    """`-ExecutionPolicy` ne vaut que pour le processus : rien de persistant ne doit s'y ajouter."""
    assert launcher.count(b"-ExecutionPolicy Bypass") == 1
    assert_policy_only_on_the_process_line(launcher)


@pytest.mark.parametrize(
    "added",
    [
        b"Set-ExecutionPolicy Bypass -Scope CurrentUser -Force",
        b"set-executionpolicy unrestricted",
        b"$env:PSExecutionPolicyPreference='Bypass'",
    ],
)
def test_a_persisted_policy_in_the_launcher_is_caught(launcher, added):
    """Mutation (a) gardée : ce qu'on glisserait dans le script ou le `-Command` est vu."""
    script = guest_launcher.SCRIPT_MARK.encode() + CRLF
    in_script = launcher.replace(script, script + added + CRLF, 1)
    in_command = launcher.replace(b"$ErrorActionPreference='Stop';", added + b";", 1)
    for mutant in (in_script, in_command):
        assert mutant != launcher
        with pytest.raises(AssertionError):
            assert_policy_only_on_the_process_line(mutant)


def test_a_probe_that_refuses_to_answer_skips_with_its_reason(monkeypatch):
    """Mutation (b) gardée : un runner muet saute la moitié dynamique, sans la faire échouer."""
    refused = subprocess.CompletedProcess(
        POLICY_PROBE, 1, b"", b"Access denied by policy\r\nsecond line\r\n"
    )
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: refused)
    with pytest.raises(pytest.skip.Exception) as skipped:
        execution_policies()
    assert "code 1" in str(skipped.value)
    assert "Access denied by policy" in str(skipped.value)
    assert "second line" not in str(skipped.value)


@pytest.mark.parametrize("typed", ["", " ", "0" * LAUNCHER_CODE_CHARS, 'x" & echo pwned'])
def test_embedded_check_refuses_a_wrong_code(launcher, tmp_path, typed):
    done = run_embedded_check(launcher, typed, tmp_path)
    assert done.returncode == 1
    assert CODE_REFUSED in done.stdout
    assert not (tmp_path / "profile" / "Zomboid").exists()


@pytest.mark.skipif(
    sys.platform == "win32", reason="test_windows_launcher_installs_the_mod_and_connects"
)
@pytest.mark.parametrize("shape", [str, str.upper, lambda code: f" {code[:4]} {code[4:]} "])
def test_embedded_check_admits_the_code_whatever_its_case_and_spaces(
    launcher, tmp_path, shape
):
    done = run_embedded_check(launcher, shape(launcher_code(launcher)), tmp_path)
    assert CODE_REFUSED not in done.stdout
    assert b"Project Zomboid was not found" in done.stdout


def test_embedded_check_refuses_the_right_code_on_a_changed_byte(launcher, tmp_path):
    done = run_embedded_check(alter_payload(launcher), launcher_code(launcher), tmp_path)
    assert done.returncode == 1
    assert CODE_REFUSED in done.stdout


# P9F18 : le code est une option, éteinte par défaut -----------------------------------------

CODE_WORDS = (b"certutil", b"set /p", b"PZDUEL_TYPED", b"Test-Code", b"CodeChars", b"CodeRefused")


def script_of(launcher: bytes) -> list[bytes]:
    lines = lines_of(launcher)
    start = lines.index(guest_launcher.SCRIPT_MARK.encode())
    return lines[start + 1 : lines.index(guest_launcher.DATA_MARK.encode())]


def test_p9f18_default_launcher_asks_nothing_and_ends_on_the_launch(direct, port):
    """Par défaut, le `.bat` ne demande rien : ni saisie, ni `pause`, ni `certutil`, et il finit
    par le lancement du jeu.

    Mutation : `check: bool = True` dans `build_launcher`, ou `BATCH_DIRECT = BATCH` — la saisie
    du code, `certutil` et `pause` reviennent dans le fichier par défaut.
    """
    assert direct == build_launcher(ADDRESS, port, PASSWORD, MOD_SRC, check=False, invitation=INVITATION)
    header = batch_header(direct)
    for word in (*CODE_WORDS, b"pause", b"choice"):
        assert not any(word in line.lower() for line in map(bytes.lower, header)), word
    for word in CODE_WORDS:
        assert word not in direct, word
    # Rien avant PowerShell que la mise en place : aucune ligne n'écrit ni ne lit.
    call = next(i for i, line in enumerate(header) if b"powershell.exe" in line)
    assert header[:call] == [
        b"@echo off",
        b"setlocal EnableExtensions DisableDelayedExpansion",
        b'set "PZDUEL_SELF=%~f0"',
    ]
    assert header[-1] == b"exit /b %PZDUEL_CODE%"
    # Le script : ses fonctions, puis l'installation et le lancement, sans contrôle devant.
    script = script_of(direct)
    body = script[script.index(b"$stage = $null") :]
    assert script[script.index(b"$stage = $null") - 2] == b"}"
    start = body.index(b"        Start-Client $client $join $context $attempt")
    assert body.index(b"    Write-Mod $Lines $data $staged") < start
    assert not any(line.startswith(b"if (-not (Test-") for line in script)
    assert body[-1] == b"exit $code"


def test_p9f18_failure_of_the_default_launcher_waits_without_asking(direct):
    """Un échec reste lisible quelques secondes, puis la fenêtre se ferme seule : `timeout`, pas
    `pause`. Mutation : retirer la ligne `timeout` de `BATCH_DIRECT` — l'erreur disparaît avec
    la fenêtre, sans avoir pu être lue."""
    header = batch_header(direct)
    wait = f'if not "%PZDUEL_CODE%"=="0" timeout /t {guest_launcher.FAILURE_READ_S}'.encode()
    assert header[-2] == wait
    assert 0 < guest_launcher.FAILURE_READ_S <= 60
    assert sum(b"timeout" in line for line in header) == 1


def test_p9f18_check_gives_back_the_launcher_of_before(launcher):
    """Le code porte sur le fichier actuel entier ; son refus précède toute préparation."""
    assert launcher_code(launcher) == hashlib.sha256(launcher).hexdigest()[:16]
    assert b"ComputeHash([IO.File]::ReadAllBytes($Path))" in launcher
    assert context_of(launcher) == INVITATION
    lines = lines_of(launcher)
    data = lines.index(guest_launcher.DATA_MARK.encode())
    expected = [
        *guest_launcher.BATCH.splitlines(),
        guest_launcher.SCRIPT_MARK,
        *guest_launcher.POWERSHELL.splitlines(),
    ]
    assert lines[:data] == [line.encode() for line in expected]
    header = batch_header(launcher)
    assert sum(line.startswith(b'set /p "PZDUEL_TYPED=') for line in header) == 1
    assert any(b"certutil -hashfile" in line for line in header)
    assert b'if not "%PZDUEL_CODE%"=="0" pause' in header
    script = script_of(launcher)
    gate = script.index(b"if (-not (Test-Code $env:PZDUEL_SELF $env:PZDUEL_TYPED)) {")
    assert script[gate + 3] == b"    exit 1"
    assert gate < script.index(b"$stage = $null")


def test_p9f18_the_code_is_the_only_difference_between_the_two_launchers(launcher, direct):
    """Le lanceur direct est l'autre, moins le code : même recherche du jeu, même installation,
    même restauration du mod précédent. Mutation : écrire un `POWERSHELL_DIRECT` à part, qui
    oublierait `Save-Previous` ou le retour de l'ancien mod."""
    checked, plain = script_of(launcher), script_of(direct)
    moves = difflib.SequenceMatcher(None, checked, plain, autojunk=False).get_opcodes()
    assert {tag for tag, *_ in moves} == {"equal", "delete"}
    removed = [line for tag, i, j, _, _ in moves if tag == "delete" for line in checked[i:j]]
    assert len(removed) == len(checked) - len(plain) == 15
    assert sum(b"Code" in line for line in removed) == 6
    for kept in (b"function Save-Previous", b"function Wait-Client", b"function Find-Client"):
        assert any(line.startswith(kept) for line in plain)
    assert b"            if ($replacing) { Move-Item -LiteralPath $previous -Destination $target }" in plain
    # Les données, elles, sont les mêmes octets.
    mark = CRLF + guest_launcher.DATA_MARK.encode() + CRLF
    assert direct[direct.index(mark) :] == launcher[launcher.index(mark) :]


@pytest.mark.parametrize("check", [False, True], ids=["direct", "code"])
def test_p9f18_join_line_carries_its_three_values_in_both_modes(port, check):
    """`::PZDUEL-JOIN <ip> <port> <mdp>` : c'est là que le lanceur retrouve ses paramètres, avec
    ou sans code. Mutation : `f"{JOIN_MARK} {address} {port}"` quand `check` est faux — le
    lanceur direct n'a plus de mot de passe à donner au jeu."""
    built = build_launcher(ADDRESS, port, PASSWORD, MOD_SRC, check=check, invitation=INVITATION)
    lines = lines_of(built)
    data = lines.index(guest_launcher.DATA_MARK.encode())
    assert lines[data + 1] == f"{JOIN_MARK} {ADDRESS} {port} {PASSWORD}".encode()
    assert sum(line.startswith(JOIN_MARK.encode() + b" ") for line in lines) == 1
    assert built.count(PASSWORD.encode()) == 1
    script = script_of(built)
    assert b"    if ($join.Count -ne 4 -or $join[0] -cne '::PZDUEL-JOIN') { throw $Damaged }" in script
    assert any(b"' +password ' + $Join[3]" in line for line in script)


def test_p9f18_default_launcher_keeps_the_format_and_the_mod(direct, tmp_path):
    assert direct.isascii()
    assert direct.count(b"\n") == direct.count(b"\r") == direct.count(CRLF)
    assert max(map(len, lines_of(direct))) <= MAX_LINE_BYTES
    assert len(direct) < MAX_LAUNCHER_BYTES
    assert guest_launcher.BATCH_DIRECT.isascii() and guest_launcher.POWERSHELL_DIRECT.isascii()
    assert unpack_mod(direct, tmp_path / "mod") > 0
    assert mod_fingerprint(tmp_path / "mod") == mod_fingerprint(MOD_SRC)
    assert_policy_only_on_the_process_line(direct)


# Le jeu doit tourner, et le mod remplacé reste (P19F6) ---------------------------------------

NOT_STARTED = b"Project Zomboid did not start, or closed at once."


def test_start_budgets_match_the_python_constants():
    script = guest_launcher.POWERSHELL
    assert f"$StartSeconds = {CLIENT_START_S}\n" in script
    assert f"$SettleSeconds = {CLIENT_SETTLE_S}\n" in script
    assert CLIENT_START_S > CLIENT_SETTLE_S > 0
    assert f"$ModId + '{PREVIOUS_SUFFIX}'" in script


def test_success_is_decided_by_the_game_process_not_the_started_one():
    """Le lancement passe par le shell : l'objet de `Start` ne prouve pas que le jeu tourne."""
    script = guest_launcher.POWERSHELL
    start = script.index("Start-Client $client $join")
    assert script.index("$before = Get-ClientIds") < start < script.index("Wait-Client $before")
    assert script.index("Wait-Client $before") < script.index("$code = 0")
    assert "[void][Diagnostics.Process]::Start($info)" in script


def plan_posix_client(folder: Path, stay_s: float) -> Path:
    """Le client trouvé par le chemin Steam par défaut de `run_embedded_check`."""
    game = folder / "no-steam" / "Steam" / "steamapps" / "common" / "ProjectZomboid"
    game.mkdir(parents=True)
    client = game / "ProjectZomboid64.exe"
    args = folder / "client-args.txt"
    client.write_text(f'#!/bin/sh\necho "$@" > "{args}"\nsleep {stay_s}\n', encoding="ascii")
    client.chmod(0o755)
    return args


def posix_guest_mod(folder: Path) -> tuple[Path, str]:
    mod = folder / "profile" / "Zomboid" / "mods" / MOD_ID
    mod.mkdir(parents=True)
    (mod / "old.txt").write_text("old", encoding="utf-8")
    return mod, mod_fingerprint(mod)


def stages_of(folder: Path) -> list[Path]:
    return sorted((folder / "profile" / "Zomboid").glob(f".{MOD_ID}-*"))


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("damage", ["missing", "misplaced", "wrong-marker", "empty", "extra-field"])
def test_p7_damaged_wait_marker_refuses_before_install_or_launch(port, tmp_path, check, damage):
    launcher = build_launcher(ADDRESS, port, PASSWORD, MOD_SRC, invitation=INVITATION, check=check)
    lines = lines_of(launcher)
    index = lines.index(guest_launcher.DATA_MARK.encode()) + 2
    if damage == "missing":
        del lines[index]
    elif damage == "misplaced":
        lines[index], lines[index + 1] = lines[index + 1], lines[index]
    elif damage == "wrong-marker":
        lines[index] = lines[index].replace(b"::PZDUEL-WAIT", b"::PZDUEL-OTHER")
    elif damage == "empty":
        lines[index] = b"::PZDUEL-WAIT "
    else:
        lines[index] += b" extra"
    damaged = CRLF.join(lines) + CRLF
    args = plan_posix_client(tmp_path, 1)
    mod, before = posix_guest_mod(tmp_path)

    done = run_embedded_check(damaged, launcher_code(damaged) if check else "", tmp_path)

    assert done.returncode == 1, done.stdout
    assert b"This launcher file is damaged. Ask the host for a new one." in done.stdout
    assert not args.exists()
    assert mod_fingerprint(mod) == before
    assert stages_of(tmp_path) == []


@pytest.mark.skipif(sys.platform == "win32", reason="test_windows_client_closing_at_once_fails")
def test_client_closing_at_once_fails_and_puts_the_old_mod_back(launcher, tmp_path):
    """Constat 2 de P19F6 : un jeu qui se ferme aussitôt était rapporté comme un succès."""
    args = plan_posix_client(tmp_path, 1)
    mod, before = posix_guest_mod(tmp_path)

    done = run_embedded_check(launcher, launcher_code(launcher), tmp_path)

    assert args.exists(), done.stdout
    assert done.returncode == 1, done.stdout
    assert NOT_STARTED in done.stdout
    assert mod_fingerprint(mod) == before
    (stage,) = stages_of(tmp_path)
    assert mod_fingerprint(stage / "rejected") == mod_fingerprint(MOD_SRC)
    assert str(stage / "rejected").encode() in done.stdout.replace(b"\n", b"")
    assert not (mod.parent.parent / f"{MOD_ID}{PREVIOUS_SUFFIX}").exists()


@pytest.mark.skipif(
    sys.platform == "win32", reason="test_windows_previous_mod_is_replaced_not_merged"
)
def test_running_client_succeeds_and_keeps_the_previous_mod(launcher, tmp_path):
    """Constat 4 de P19F6 : l'ancien `duelcore` est gardé hors de `mods`, et le lanceur le dit."""
    plan_posix_client(tmp_path, CLIENT_SETTLE_S + 3)
    mod, before = posix_guest_mod(tmp_path)
    backup = mod.parent.parent / f"{MOD_ID}{PREVIOUS_SUFFIX}"

    done = run_embedded_check(launcher, launcher_code(launcher), tmp_path)

    assert done.returncode == 0, done.stdout
    assert NOT_STARTED not in done.stdout
    assert mod_fingerprint(mod) == mod_fingerprint(MOD_SRC)
    assert mod_fingerprint(backup) == before
    assert b"was not deleted" in done.stdout
    assert str(backup).encode() in done.stdout.replace(b"\n", b"")
    assert stages_of(tmp_path) == []

    # Une revanche relance le même `.bat` : le mod d'origine de l'invité reste la sauvegarde.
    again = run_embedded_check(launcher, launcher_code(launcher), tmp_path)

    assert again.returncode == 0, again.stdout
    assert mod_fingerprint(backup) == before
    assert mod_fingerprint(mod) == mod_fingerprint(MOD_SRC)
    assert stages_of(tmp_path) == []


# AC33 : mots de passe -----------------------------------------------------------------------


@pytest.mark.parametrize("password", HOSTILE_PASSWORDS)
def test_hostile_password_is_refused_without_being_cited(port, password):
    with pytest.raises(LauncherRefused) as refused:
        build_launcher(ADDRESS, port, password, MOD_SRC, invitation=INVITATION)
    assert password not in str(refused.value)
    assert password not in repr(refused.value)


def test_generated_passwords_are_never_refused(port):
    for _ in range(HEX_DRAWS):
        password = gen_secret()
        assert password.encode() in build_launcher(ADDRESS, port, password, MOD_SRC, invitation=INVITATION)


@pytest.mark.parametrize("password", ["a", "A.b_c-9", "-x", "..", "0" * 64])
def test_whitelist_admits_its_whole_alphabet(port, password):
    assert password.encode() in build_launcher(ADDRESS, port, password, MOD_SRC, invitation=INVITATION)


@pytest.mark.parametrize("password", ["", "a\n", "a\r\nb", "a\tb", "é", "١", None, 12, b"abc"])
def test_whitelist_refuses_the_rest(port, password):
    with pytest.raises(LauncherRefused):
        build_launcher(ADDRESS, port, password, MOD_SRC, invitation=INVITATION)


# H7 : adresses et port ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "address",
    [
        "192.168.1.20",
        "10.0.0.1",
        "8.8.8.8",
        "203.0.113.7",
        "example.org",
        "EXAMPLE.org",
        "example.org.",
        "my-host",
        "a1.b2.example",
        "1.example.org",
    ],
)
def test_usable_addresses(address, port):
    assert is_usable_address(address)
    assert f" {address} ".encode() in build_launcher(
        address, port, PASSWORD, MOD_SRC, invitation=invitation_at(address)
    )


@pytest.mark.parametrize(
    "address",
    [
        "",
        ".",
        "127.0.0.1",
        "127.9.9.9",
        "127.1",
        "2130706433",
        "0x7f.1",
        "0x7f000001",
        "017700000001",
        "0.0.0.0",
        "169.254.1.1",
        "localhost",
        "LOCALHOST",
        "localhost.",
        "LocalHost.",
        "foo.localhost",
        "256.1.1.1",
        "1.2.3",
        "1.2.3.4.",
        "1.2.3.4.5",
        "010.0.0.1",
        "-host",
        "host-",
        "a..b",
        "a b",
        "a&b",
        "a_b",
        'a"b',
        "%PATH%",
        "é.example",
        "host\n",
        "::1",
        "x" * 64,
        ".".join(["a" * 60] * 5),
        None,
        7,
    ],
)
def test_unusable_addresses(address, port):
    assert not is_usable_address(address)
    with pytest.raises(LauncherRefused) as refused:
        build_launcher(address, port, PASSWORD, MOD_SRC, invitation=INVITATION)
    if address and isinstance(address, str):
        assert address not in str(refused.value)


@pytest.mark.parametrize("value", [0, -1, 65536, True, "17271", 17271.0, None])
def test_invalid_port_is_refused(value):
    with pytest.raises(LauncherRefused):
        build_launcher(ADDRESS, value, PASSWORD, MOD_SRC, invitation=INVITATION)


# Vrai Windows (D-A) -------------------------------------------------------------------------

if sys.platform == "win32":
    RUN_TIMEOUT_S = 120
    # Deux budgets d'attente : le lanceur compile puis lance le double (20 s en local).
    ARGS_WAIT_S = 2 * WAIT_S
    POLL_S = 0.05
    GAME_FOLDER = Path("steamapps") / "common" / "ProjectZomboid"
    CLIENT_NAME = "ProjectZomboid64.exe"
    # Le lanceur n'annonce un succès qu'après `CLIENT_SETTLE_S` secondes de jeu (P19F6).
    CLIENT_STAY_MS = (CLIENT_SETTLE_S + 5) * 1000

    @pytest.fixture(scope="session")
    def compiled_client(tmp_path_factory):
        return compile_windows_client(tmp_path_factory.mktemp("client") / "client.exe")

    class Guest:
        """Le poste d'un invité : profil avec espace et `é`, Steam par défaut sans PZ."""

        def __init__(self, root: Path, client: Path) -> None:
            self.root = root
            self.client = client
            self.profile = root / "Guest é user"
            self.steam = root / "Program Files (x86)" / "Steam"
            self.work = root / "work"
            self.args_file = root / "client-args.txt"
            self.mods = self.profile / "Zomboid" / "mods"
            self.mod = self.mods / MOD_ID
            self.bat = root / "pz-duel-join.bat"
            for folder in (self.profile, self.steam, self.work):
                folder.mkdir(parents=True)

        def install_game(self, library: Path | None = None) -> Path:
            return self.place_client((library or self.steam) / GAME_FOLDER)

        def place_client(self, folder: Path) -> Path:
            folder.mkdir(parents=True)
            target = folder / CLIENT_NAME
            shutil.copyfile(self.client, target)
            plan_windows_client(target, self.args_file, stay_ms=CLIENT_STAY_MS)
            return folder

        def old_mod(self) -> str:
            self.mod.mkdir(parents=True)
            (self.mod / "old.txt").write_text("old", encoding="utf-8")
            return mod_fingerprint(self.mod)

        def run(
            self,
            launcher: bytes,
            answer: bytes = b"",
            bat: Path | None = None,
            typed: bytes | None = None,
            _service=None,
        ) -> subprocess.CompletedProcess[bytes]:
            """Saisit le code du fichier lancé, sauf `typed` ; `b""` ne laisse rien à lire."""
            if _service is None:
                with StartService() as local:
                    return self.run(launcher, answer, bat, typed, _service=local)
            launcher = _service.launcher(launcher)
            target = bat or self.bat
            target.write_bytes(launcher)
            typed = launcher_code(launcher).encode("ascii") if typed is None else typed
            feed = typed + CRLF + answer if typed else b""
            env = dict(os.environ)
            env["USERPROFILE"] = str(self.profile)
            env["PROGRAMFILES(X86)"] = str(self.steam.parent)
            # La ligne de l'Explorateur au double-clic : `list2cmdline` ne protégerait pas `&`.
            command = f'cmd.exe /d /c ""{target}" "'
            options = {"capture_output": True, "cwd": self.work, "env": env}
            if not answer:
                return subprocess.run(command, input=feed, timeout=RUN_TIMEOUT_S, **options)
            # `set /p` lit par blocs et ne rembobine qu'un fichier : un tube perdrait la réponse.
            feed_file = self.root / "typed.txt"
            feed_file.write_bytes(feed)
            with feed_file.open("rb") as stdin:
                return subprocess.run(command, stdin=stdin, timeout=RUN_TIMEOUT_S, **options)

        def client_args(self) -> list[str]:
            deadline = time.monotonic() + ARGS_WAIT_S
            while not (self.args_file.exists() and self.args_file.read_text(encoding="utf-8")):
                assert time.monotonic() < deadline, "le double n'a pas été lancé"
                time.sleep(POLL_S)
            return self.args_file.read_text(encoding="utf-8").split()

    @pytest.fixture
    def guest(tmp_path, compiled_client):
        assert not steam_from_registry(), "Steam réel présent : ces tests lanceraient le vrai jeu"
        return Guest(tmp_path, compiled_client)

    def expected_args(port: int, password: str = PASSWORD) -> list[str]:
        return ["-nosteam", "+connect", f"{ADDRESS}:{port}", "+password", password]

    def staging_left(guest: Guest) -> list[Path]:
        """Ce que le lanceur laisse dans `Zomboid`, hors `mods` et la sauvegarde annoncée."""
        backup = guest.mods.parent / f"{MOD_ID}{PREVIOUS_SUFFIX}"
        return [path for path in guest.mods.parent.iterdir() if path not in (guest.mods, backup)]

    def test_windows_two_generations_are_identical(port):
        first = build_launcher(ADDRESS, port, PASSWORD, MOD_SRC, invitation=INVITATION)
        assert build_launcher(ADDRESS, port, PASSWORD, MOD_SRC, invitation=INVITATION) == first

    def test_windows_launcher_installs_the_mod_and_connects(guest, launcher, port):
        guest.install_game()

        done = guest.run(launcher)

        assert done.returncode == 0, done.stdout
        assert mod_fingerprint(guest.mod) == mod_fingerprint(MOD_SRC)
        assert guest.client_args() == expected_args(port)
        assert staging_left(guest) == []

    def test_windows_other_mod_stays_and_second_run_is_stable(guest, launcher):
        guest.install_game()
        other = guest.mods / "autremod"
        other.mkdir(parents=True)
        (other / "mod.info").write_text("name=autre\n", encoding="utf-8")
        before = mod_fingerprint(other)

        assert guest.run(launcher).returncode == 0
        first = mod_fingerprint(guest.mod)
        assert guest.run(launcher).returncode == 0

        assert mod_fingerprint(other) == before
        assert mod_fingerprint(guest.mod) == first == mod_fingerprint(MOD_SRC)

    def test_windows_previous_mod_is_replaced_not_merged(guest, launcher):
        guest.install_game()
        before = guest.old_mod()

        done = guest.run(launcher)

        assert done.returncode == 0, done.stdout
        assert not (guest.mod / "old.txt").exists()
        assert mod_fingerprint(guest.mod) == mod_fingerprint(MOD_SRC)
        backup = guest.mods.parent / f"{MOD_ID}{PREVIOUS_SUFFIX}"
        assert mod_fingerprint(backup) == before
        assert b"was not deleted" in done.stdout

    def test_windows_client_closing_at_once_fails(guest, launcher, port):
        folder = guest.install_game()
        plan_windows_client(folder / CLIENT_NAME, guest.args_file, code=1, stay_ms=500)
        before = guest.old_mod()

        done = guest.run(launcher)

        assert done.returncode != 0
        assert NOT_STARTED in done.stdout
        assert guest.client_args() == expected_args(port)
        assert mod_fingerprint(guest.mod) == before
        (stage,) = staging_left(guest)
        assert mod_fingerprint(stage / "rejected") == mod_fingerprint(MOD_SRC)
        assert not (guest.mods.parent / f"{MOD_ID}{PREVIOUS_SUFFIX}").exists()

    @pytest.mark.parametrize("password", HOSTILE_PASSWORDS)
    def test_windows_hostile_password_leaves_no_file(guest, port, password):
        """Refusé, ou reçu à l'identique : le `pwned.txt` n'existe dans aucun des deux cas."""
        guest.install_game()
        try:
            launcher = build_launcher(ADDRESS, port, password, MOD_SRC, invitation=INVITATION)
        except LauncherRefused as refused:
            assert password not in str(refused)
        else:
            assert guest.run(launcher).returncode == 0
            assert guest.client_args() == expected_args(port, password)
        assert list(guest.root.rglob("pwned.txt")) == []

    @pytest.mark.parametrize("password", ["A.b_c-9", "-x", "0f" * 32])
    def test_windows_admitted_password_arrives_unchanged(guest, port, password):
        guest.install_game()

        done = guest.run(build_launcher(ADDRESS, port, password, MOD_SRC, invitation=INVITATION))

        assert done.returncode == 0, done.stdout
        assert guest.client_args() == expected_args(port, password)
        assert password.encode() not in done.stdout + done.stderr

    def test_windows_empty_answer_fails_and_keeps_the_mod(guest, launcher):
        before = guest.old_mod()

        done = guest.run(launcher)

        assert done.returncode != 0
        assert b"not found" in done.stdout
        assert mod_fingerprint(guest.mod) == before
        assert not guest.args_file.exists()
        assert staging_left(guest) == []

    def test_windows_empty_answer_creates_nothing(guest, launcher):
        assert guest.run(launcher).returncode != 0
        assert not guest.mods.parent.exists()

    def test_windows_typed_folder_succeeds(guest, launcher, port):
        folder = guest.place_client(guest.root / "Jeux" / "PZ")

        done = guest.run(launcher, f"{folder}\r\n".encode("ascii"))

        assert done.returncode == 0, done.stdout
        assert guest.client_args() == expected_args(port)
        assert mod_fingerprint(guest.mod) == mod_fingerprint(MOD_SRC)

    def test_windows_wrong_typed_folder_fails_and_keeps_the_mod(guest, launcher):
        before = guest.old_mod()

        done = guest.run(launcher, f"{guest.work}\r\n".encode("ascii"))

        assert done.returncode != 0
        assert mod_fingerprint(guest.mod) == before
        assert not guest.args_file.exists()

    def test_windows_altered_payload_fails_like_a_missing_game(guest, launcher):
        missing = guest.run(launcher).returncode
        guest.install_game()
        before = guest.old_mod()

        done = guest.run(alter_payload(launcher))

        assert done.returncode == missing != 0
        assert b"damaged" in done.stdout
        assert mod_fingerprint(guest.mod) == before
        assert not guest.args_file.exists()
        assert staging_left(guest) == []

    def test_windows_unstartable_client_puts_the_old_mod_back(guest, launcher):
        folder = guest.install_game()
        (folder / CLIENT_NAME).write_bytes(b"not a program")
        before = guest.old_mod()

        done = guest.run(launcher)

        assert done.returncode != 0
        assert mod_fingerprint(guest.mod) == before
        assert PASSWORD.encode() not in done.stdout + done.stderr
        assert staging_left(guest) == []

    def assert_refused_untouched(guest: Guest, done, before: str) -> None:
        assert done.returncode != 0
        assert CODE_REFUSED in done.stdout
        assert b"not found" not in done.stdout
        assert mod_fingerprint(guest.mod) == before
        assert not guest.args_file.exists()
        assert staging_left(guest) == []

    @pytest.mark.parametrize("typed", [b"", b"0" * 16, b'x" & echo pwned>pwned.txt'])
    def test_windows_wrong_code_stops_before_the_game(guest, launcher, typed):
        guest.install_game()
        before = guest.old_mod()

        done = guest.run(launcher, typed=typed)

        assert_refused_untouched(guest, done, before)
        assert list(guest.root.rglob("pwned.txt")) == []

    def test_windows_changed_byte_is_refused_with_the_code_of_the_host(guest, launcher):
        guest.install_game()
        before = guest.old_mod()

        done = guest.run(alter_payload(launcher), typed=launcher_code(launcher).encode("ascii"))

        assert_refused_untouched(guest, done, before)

    def test_windows_inherited_value_is_no_default_for_the_code(guest, launcher, monkeypatch):
        guest.install_game()
        before = guest.old_mod()
        monkeypatch.setenv("PZDUEL_TYPED", launcher_code(launcher))

        done = guest.run(launcher, typed=b"")

        assert_refused_untouched(guest, done, before)

    def test_windows_code_matches_what_certutil_prints(guest, launcher):
        """Le contrôle fait avant d'ouvrir le fichier : un `.bat` substitué ne le fausse pas."""
        guest.bat.write_bytes(launcher)
        done = subprocess.run(
            ["certutil", "-hashfile", str(guest.bat), "SHA256"], capture_output=True, check=True
        )
        digest = done.stdout.splitlines()[1].replace(b" ", b"").decode("ascii")
        assert digest.startswith(launcher_code(launcher))

    def test_windows_execution_policy_is_unchanged_after_a_run(guest, launcher):
        assert_policy_only_on_the_process_line(launcher)
        guest.install_game()
        before = execution_policies()

        assert guest.run(launcher).returncode == 0

        assert execution_policies() == before

    def test_windows_second_library_is_found_without_input(guest, launcher, port):
        first = guest.root / "first library"
        second = guest.root / "other root" / "Games é"
        vdf = guest.steam / "steamapps" / "libraryfolders.vdf"
        vdf.parent.mkdir(parents=True)
        escaped = [str(folder).replace("\\", "\\\\") for folder in (first, second)]
        vdf.write_text(
            '"libraryfolders"\n{\n'
            f'\t"0"\n\t{{\n\t\t"path"\t\t"{escaped[0]}"\n\t}}\n'
            f'\t"1"\n\t{{\n\t\t"path"\t\t"{escaped[1]}"\n'
            '\t\t"apps"\n\t\t{\n\t\t\t"108600"\t\t"1"\n\t\t}\n\t}\n}\n',
            encoding="utf-8",
        )
        guest.install_game(second)

        done = guest.run(launcher)

        assert done.returncode == 0, done.stdout
        assert b"not found" not in done.stdout
        assert guest.client_args() == expected_args(port)

    @pytest.mark.parametrize("name", ["100% sûr", "a!b", "x&y", "(z) ^w"])
    def test_windows_self_path_with_cmd_characters(guest, launcher, port, name):
        """`%`, `!`, `&` et `^` dans `%~f0` : le `.bat` se relit quand même (risque de P11)."""
        guest.install_game()
        folder = guest.root / name
        folder.mkdir()

        done = guest.run(launcher, bat=folder / "pz-duel-join.bat")

        assert done.returncode == 0, done.stdout
        assert guest.client_args() == expected_args(port)

    def test_windows_closed_input_does_not_hang_the_pause(guest, launcher):
        """`pause` sur une entrée fermée rend aussitôt : AC34 en dépend (risque de P11)."""
        started = time.monotonic()
        done = guest.run(launcher)
        assert done.returncode != 0
        assert time.monotonic() - started < RUN_TIMEOUT_S
        assert b"launcher failed" in done.stdout

    # P9F18 : le lanceur par défaut, sans code.

    def test_windows_default_launcher_installs_and_connects_without_any_input(
        guest, direct, port
    ):
        """Rien à saisir : l'entrée est vide, et le jeu part quand même."""
        guest.install_game()
        before = guest.old_mod()

        done = guest.run(direct, typed=b"")

        assert done.returncode == 0, done.stdout
        assert CODE_REFUSED not in done.stdout
        assert b"Type the code" not in done.stdout
        assert mod_fingerprint(guest.mod) == mod_fingerprint(MOD_SRC) != before
        assert guest.client_args() == expected_args(port)
        assert staging_left(guest) == []

    def test_windows_default_launcher_fails_without_hanging_on_a_closed_input(guest, direct):
        """`timeout` sur une entrée redirigée rend aussitôt : un échec ne bloque aucun automate."""
        started = time.monotonic()
        done = guest.run(direct, typed=b"")
        assert done.returncode != 0
        assert time.monotonic() - started < RUN_TIMEOUT_S
        assert b"launcher failed" in done.stdout
        assert not guest.args_file.exists()


# P8: execute the generated gate, including Windows PowerShell 5.1; no wait replacement.
@pytest.fixture(scope="session")
def observable_binary(tmp_path_factory):
    if sys.platform == "win32":
        return compile_observable_client(tmp_path_factory.mktemp("observable"))
    return None


@pytest.fixture
def gate_guest(tmp_path, observable_binary):
    args = observable_client(tmp_path, observable_binary)
    with StartService() as service:
        yield service, args


def gate_launcher(port, check, **timing):
    return build_launcher(ADDRESS, port, PASSWORD, MOD_SRC, check=check,
                          invitation={**INVITATION, **timing})


def execute_gate(launcher, folder, service, **options):
    typed = launcher_code(launcher) if b"Test-Code" in launcher else ""
    return run_embedded_check(launcher, typed, folder, service=service, timeout_s=20, **options)


def launches(args):
    return args.read_text(encoding="utf-8").splitlines() if args.exists() else []


def elapsed_events(done, event):
    events = [json.loads(line) for line in re.findall(rb'TEST-ELAPSED: (.*)', done.stdout)]
    return [item for item in events if item["event"] == event]


def assert_guest_failure(done, args, mod, before, *, unavailable=False, limit=False):
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert launches(args) == [] and mod_fingerprint(mod) == before
    output = done.stdout.lower()
    if unavailable:
        assert b"new file" in output and b"optional code" in output
        assert b"run this file again" not in output and b"reopen this file" not in output
    else:
        assert b"host" in output and b"reopen this file" in output
        assert b"current lobby" in output
    if limit:
        assert b"guest wait limit" in output
    for secret in (PASSWORD, INVITATION["token"], INVITATION["lobby_id"]):
        assert secret.encode() not in done.stdout + done.stderr


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("operation", ["POST", "GET"])
def test_p11_new_launcher_rejects_missing_deadline_expired(
    port, tmp_path, gate_guest, check, operation,
):
    service, args = gate_guest
    mod, before = posix_guest_mod(tmp_path)
    reply = legacy_start_status()
    assert set(start_status()) - set(reply) == {"deadline_expired"}
    (service.posts if operation == "POST" else service.gets).append(reply)
    done = execute_gate(gate_launcher(port, check), tmp_path, service)
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert launches(args) == [] and mod_fingerprint(mod) == before
    assert b"compatible contract-2 readiness service" in done.stdout
    assert b"host" in done.stdout.lower()
    assert stages_of(tmp_path) == []
    assert [call[0] for call in service.calls] == (
        ["POST"] if operation == "POST" else ["POST", "GET"])
    for headers in service.request_headers:
        assert [(key.lower(), value) for key, value in headers
                if key.lower() == "x-pzduel-start-contract"] == [("x-pzduel-start-contract", "2")]


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("suggestion", [1e-10, 1e10])
@pytest.mark.parametrize("offset", [-3600, 3600])
def test_p10_saved_elapsed_budget_and_cadence(
    port, tmp_path, gate_guest, check, suggestion, offset
):
    service, args = gate_guest
    mod, before = posix_guest_mod(tmp_path)
    service.default = start_status(phase="readiness", go=None, launch_authorized=False,
        remaining_s=0, deadline_expired=True, timeout_missing=["A"],
        go_poll_s=suggestion, go_request_timeout_s=suggestion)
    done = execute_gate(gate_launcher(port, check, guest_wait_s=0.2, go_poll_s=0.05),
        tmp_path, service, elapsed_clock={}, wall_offset_s=offset)
    assert_guest_failure(done, args, mod, before, limit=True)
    assert len(elapsed_events(done, "start")) == 1
    responses = elapsed_events(done, "response")
    assert [item["method"] for item in responses] == ["POST"] + ["GET"] * 4
    assert [item["elapsed"] for item in responses] == pytest.approx([0, 0, .05, .1, .15])
    assert [item["timeout"] for item in responses] == pytest.approx([.2, .2, .15, .1, .05])
    assert [call[0] for call in service.calls] == ["POST"] + ["GET"] * 4
    assert all(item["elapsed"] < .2 for item in responses)
    assert len(elapsed_events(done, "sleep")) == 4
    assert len(elapsed_events(done, "read")) >= 15
    assert b"Waiting for the host" in done.stdout
    assert stages_of(tmp_path) == []


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("poll_s", [1e-30, 1e-28, 1e-20])
def test_p10_tiny_saved_poll_still_waits(port, tmp_path, gate_guest, check, poll_s):
    service, args = gate_guest
    mod, before = posix_guest_mod(tmp_path)
    pending = start_status(phase="readiness", go=None, launch_authorized=False)
    service.posts = [pending]
    # Bound even a regressed zero-delay loop without relying on elapsed progress.
    service.gets = [pending, pending, (503, {})]
    done = execute_gate(gate_launcher(port, check, guest_wait_s=.2, go_poll_s=poll_s),
                        tmp_path, service, elapsed_clock={})
    assert_guest_failure(done, args, mod, before)
    assert [call[0] for call in service.calls] == ["POST", "GET", "GET", "GET"]
    assert [event["elapsed"] for event in elapsed_events(done, "response")] == pytest.approx(
        [0, 0, .001, .002])
    assert [event["seconds"] for event in elapsed_events(done, "sleep")] == [.001, .001]
    assert stages_of(tmp_path) == []


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("validation_s", [.02, .07])
def test_p10_poll_cadence_starts_at_response_completion(
    port, tmp_path, gate_guest, check, validation_s
):
    service, args = gate_guest
    mod, before = posix_guest_mod(tmp_path)
    service.default = start_status(phase="readiness", go=None, launch_authorized=False)
    done = execute_gate(gate_launcher(port, check, guest_wait_s=.2, go_poll_s=.05),
                        tmp_path, service, elapsed_clock={"validation_GET_s": validation_s})
    assert_guest_failure(done, args, mod, before, limit=True)
    responses = elapsed_events(done, "response")
    interval = max(.05, validation_s)
    expected_gets = [index * interval for index in range(4) if index * interval < .2]
    assert [event["elapsed"] for event in responses] == pytest.approx([0, *expected_gets])
    assert stages_of(tmp_path) == []


@pytest.mark.parametrize("check", [False, True])
def test_p10_same_attempt_authorizes_at_130_seconds(port, tmp_path, gate_guest, check):
    service, args = gate_guest
    service.posts = [start_status(phase="readiness", go=None, launch_authorized=False)]
    service.gets = [start_status(phase="readiness", go=None, launch_authorized=False,
        remaining_s=0, deadline_expired=True, timeout_missing=["A"]),
        start_status(remaining_s=0, deadline_expired=True, timeout_missing=["A", "B"])]
    done = execute_gate(gate_launcher(port, check, guest_wait_s=900, go_poll_s=130),
                        tmp_path, service, elapsed_clock={})
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert [event["elapsed"] for event in elapsed_events(done, "response")] == [0, 0, 130]
    assert [call[0] for call in service.calls] == ["POST", "GET", "GET"]
    assert len(elapsed_events(done, "start")) == 1
    assert launches(args) == [f"-nosteam +connect {ADDRESS}:{port} +password {PASSWORD}"]
    assert elapsed_events(done, "read")[-1]["caller"] == "Start-Client"
    assert done.stdout.index(b"Checking the duel mod") < done.stdout.index(b"TEST-ELAPSED:")
    assert b"Waiting for the host" in done.stdout
    assert b"reopen" not in done.stdout.lower() and b"degraded" not in done.stdout.lower()


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("response_s", [.025, .05, .1])
def test_p10_response_duration_reduces_requests(port, tmp_path, gate_guest, check, response_s):
    service, args = gate_guest
    mod, before = posix_guest_mod(tmp_path)
    service.default = start_status(phase="readiness", go=None, launch_authorized=False)
    done = execute_gate(gate_launcher(port, check, guest_wait_s=.2, go_poll_s=.05),
                        tmp_path, service, elapsed_clock={"response_s": response_s})
    assert_guest_failure(done, args, mod, before, limit=True)
    responses = elapsed_events(done, "response")
    assert [call[0] for call in service.calls].count("GET") < 4
    gets = [item["elapsed"] - response_s for item in responses if item["method"] == "GET"]
    assert gets[0] == pytest.approx(response_s)
    assert all(start < .2 for start in gets)
    assert all(b - a >= .05 + response_s - 1e-9 for a, b in zip(gets, gets[1:]))


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("boundary", ["POST", "GET", "validation-POST", "validation-GET", "spawn"])
def test_p10_authorization_at_limit_cannot_launch(port, tmp_path, gate_guest, check, boundary):
    service, args = gate_guest
    mod, before = posix_guest_mod(tmp_path)
    if boundary == "spawn":
        timing = {"before_spawn_s": .2}
    elif boundary.startswith("validation-"):
        timing = {boundary.replace("-", "_") + "_s": .2}
    else:
        timing = {"response_" + boundary + "_s": .2}
    done = execute_gate(gate_launcher(port, check, guest_wait_s=.2, go_poll_s=.05),
                        tmp_path, service, elapsed_clock=timing)
    assert_guest_failure(done, args, mod, before, limit=True)
    assert [call[0] for call in service.calls] == (
        ["POST"] if boundary in ("POST", "validation-POST") else ["POST", "GET"])
    assert stages_of(tmp_path) == []


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("operation", ["POST", "GET"])
@pytest.mark.parametrize("part", ["headers", "body"])
def test_p10_remaining_attempt_bounds_stalled_requests(
    port, tmp_path, gate_guest, check, operation, part
):
    service, args = gate_guest
    mod, before = posix_guest_mod(tmp_path)

    def stalled():
        if part == "body":
            return DelayedBody(start_status())
        service.stopping.wait(8)
        return start_status()

    # Control only the attempt clock. Leave exactly 200 ms for the real stalled
    # HTTP request, irrespective of how long the runner takes to initialize .NET.
    remaining = .2
    if operation == "POST":
        service.posts = [stalled]
        spent = 0
    else:
        service.gets = [stalled]  # Even an authorized POST must be confirmed by GET.
        spent = 1
    done = execute_gate(gate_launcher(port, check, guest_wait_s=spent + remaining,
                        go_request_timeout_s=5), tmp_path, service,
                        elapsed_clock={"response_POST_s": spent})
    assert_guest_failure(done, args, mod, before, limit=True)
    assert [call[0] for call in service.calls] == (["POST"] if operation == "POST" else ["POST", "GET"])
    assert 0 < time.monotonic() - service.calls[-1][3] < .6
    if operation == "GET":
        [response] = elapsed_events(done, "response")
        assert response["elapsed"] == spent
        assert response["timeout"] == pytest.approx(spent + remaining)
    assert stages_of(tmp_path) == []


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("operation", ["POST", "GET"])
@pytest.mark.parametrize("failure", ["403", "410", "503", "json", "lobby", "cancelled"])
def test_p10_failure_recovery_guidance(port, tmp_path, gate_guest, check, operation, failure):
    service, args = gate_guest
    mod, before = posix_guest_mod(tmp_path)
    if failure.isdigit():
        reply = int(failure), {"error": "private-service-detail"}
    elif failure == "json":
        reply = b"private-service-detail"
    elif failure == "lobby":
        reply = start_status(lobby_id="d" * 32)
    else:
        reply = start_status(phase="terminated", deadline=None, remaining_s=None,
                             go=None, launch_authorized=False)
    if operation == "POST":
        service.posts = [reply]
    else:
        service.gets = [reply]
    done = execute_gate(gate_launcher(port, check), tmp_path, service)
    assert_guest_failure(done, args, mod, before,
                         unavailable=failure in ("403", "410", "lobby", "cancelled"))
    assert b"private-service-detail" not in done.stdout + done.stderr
    assert [call[0] for call in service.calls] == (["POST"] if operation == "POST" else ["POST", "GET"])
    assert stages_of(tmp_path) == []


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("operation", ["POST", "GET"])
@pytest.mark.parametrize("response_s", [.2, .21])
@pytest.mark.parametrize("failure", ["403", "404", "410", "lobby", "cancelled"])
def test_p10_unavailable_invitation_at_limit_requests_new_file(
    port, tmp_path, gate_guest, check, operation, response_s, failure
):
    service, args = gate_guest
    mod, before = posix_guest_mod(tmp_path)
    if failure.isdigit():
        reply = int(failure), {"error": "private-service-detail"}
    elif failure == "lobby":
        reply = start_status(lobby_id="d" * 32)
    else:
        reply = start_status(phase="terminated", deadline=None, remaining_s=None,
                             go=None, launch_authorized=False)
    if operation == "POST":
        service.posts = [reply]
    else:
        service.gets = [reply]
    done = execute_gate(gate_launcher(port, check, guest_wait_s=.2), tmp_path, service,
                        elapsed_clock={"response_" + operation + "_s": response_s})
    assert_guest_failure(done, args, mod, before, unavailable=True)
    assert b"guest wait limit" not in done.stdout.lower()
    assert b"private-service-detail" not in done.stdout + done.stderr
    assert elapsed_events(done, "response")[-1]["elapsed"] == pytest.approx(response_s)
    assert [call[0] for call in service.calls] == (
        ["POST"] if operation == "POST" else ["POST", "GET"])
    assert stages_of(tmp_path) == []


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("budget", [0.05, 900, GUEST_WAIT_MAX_S])
def test_p8_embedded_context_decodes_guest_budget(port, tmp_path, check, budget):
    pwsh = shutil.which("powershell.exe" if os.name == "nt" else "pwsh")
    if pwsh is None:
        pytest.skip("PowerShell absent : le contexte embarqué n'a pas été exécuté")
    launcher = gate_launcher(port, check, guest_wait_s=budget)
    path = tmp_path / "context.bat"
    path.write_bytes(launcher)
    # Execute the generated parser directly, without depending on later wait-loop timing.
    prefix = CRLF.join(script_of(launcher)[1:]).split(b"function Read-StartResponse", 1)[0]
    data = lines_of(launcher).index(guest_launcher.DATA_MARK.encode())
    command = prefix.decode("ascii") + (
        f"\nRead-Context ([IO.File]::ReadAllLines($env:PZDUEL_CONTEXT_FILE)) {data}"
        " | ConvertTo-Json -Compress"
    )
    done = subprocess.run([pwsh, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
                          env={**os.environ, "PZDUEL_CONTEXT_FILE": str(path)},
                          capture_output=True, timeout=20)
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert json.loads(done.stdout) == {**INVITATION, "guest_wait_s": budget}


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("change", [
    {"guest_wait_s": value} for value in (
        0, -1, GUEST_WAIT_MAX_S + 0.01, True, False, None, "900", "budget-secret&", float("nan"),
        float("inf"), -float("inf"), 10 ** 400,
    )
] + [{"contract": "budget-secret&"}, {"guest_wait_s": "missing"}])
def test_p8_tampered_guest_budget_precedes_local_preparation(
    port, tmp_path, gate_guest, check, change
):
    service, args = gate_guest
    context = {**INVITATION, **change}
    if context["guest_wait_s"] == "missing":
        del context["guest_wait_s"]
    lines = lines_of(gate_launcher(port, check))
    index = lines.index(guest_launcher.DATA_MARK.encode()) + 2
    lines[index] = b"::PZDUEL-WAIT " + base64.b64encode(json.dumps(context).encode())
    done = execute_gate(CRLF.join(lines) + CRLF, tmp_path, service)
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert b"damaged" in done.stdout
    assert b"budget-secret" not in done.stdout + done.stderr
    assert PASSWORD.encode() not in done.stdout + done.stderr
    assert INVITATION["token"].encode() not in done.stdout + done.stderr
    assert not service.ready and service.calls == [] and launches(args) == []
    assert not (tmp_path / "profile" / "Zomboid").exists()


@pytest.mark.parametrize("check", [False, True], ids=["direct", "checked"])
@pytest.mark.parametrize("offset", [-300, 0, 300])
def test_p8_pending_uses_service_remaining_then_launches_once(
    port, tmp_path, gate_guest, check, offset
):
    service, args = gate_guest
    mod, before = posix_guest_mod(tmp_path)

    def pending(seconds):
        def reply():
            assert launches(args) == []
            assert mod_fingerprint(mod) == before
            return start_status(phase="readiness", go=None, launch_authorized=False,
                                remaining_s=seconds)
        return reply

    service.posts = [pending(89.4)]
    service.gets = [pending(88.4), start_status()]
    # Service suggestions cannot change the saved cadence or request timeout.
    launcher = gate_launcher(port, check, go_poll_s=1, go_request_timeout_s=5)
    started = time.time()
    done = execute_gate(launcher, tmp_path, service, wall_offset_s=offset, culture="fr-FR",
                        elapsed_clock={})
    clock_samples = [int(sample) for sample in re.findall(rb'TEST-CLOCK: (\d+)', done.stdout)]
    assert len(clock_samples) == 5, (done.stdout, done.stderr)
    assert all(started + offset - 2 <= sample <= time.time() + offset + 2
               for sample in clock_samples), clock_samples
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert b"Waiting for the host" in done.stdout
    assert b"seconds remaining" not in done.stdout
    assert b"reopen" not in done.stdout.lower()
    assert launches(args) == [f"-nosteam +connect {ADDRESS}:{port} +password {PASSWORD}"]
    assert [call[0] for call in service.calls] == ["POST", "GET", "GET"]
    assert [event["elapsed"] for event in elapsed_events(done, "response")] == [0, 0, 1]
    assert [event["timeout"] for event in elapsed_events(done, "response")] == [5, 5, 5]
    assert mod_fingerprint(mod) == mod_fingerprint(MOD_SRC)


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("installed", [False, True])
def test_p8_interrupted_wait_preserves_installed_mod(
    port, tmp_path, gate_guest, check, installed
):
    service, args = gate_guest
    service.default = start_status(phase="readiness", go=None, launch_authorized=False,
                                   go_poll_s=10)
    mod = tmp_path / "profile" / "Zomboid" / "mods" / MOD_ID
    before = posix_guest_mod(tmp_path)[1] if installed else None
    backup = mod.parent.parent / f"{MOD_ID}{PREVIOUS_SUFFIX}"
    backup.mkdir(parents=True)
    (backup / "earlier.txt").write_text("earlier", encoding="utf-8")
    backup_before = mod_fingerprint(backup)

    done = execute_gate(gate_launcher(port, check, go_poll_s=10), tmp_path, service,
                        interrupt_wait=True)

    assert b"TEST-PIPELINE-STOPPED" in done.stdout, (done.stdout, done.stderr)
    if installed:
        assert mod_fingerprint(mod) == before
    else:
        assert not mod.exists()
    assert mod_fingerprint(backup) == backup_before
    assert stages_of(tmp_path) == []
    assert service.ready and [call[0] for call in service.calls] == ["POST", "GET"]
    assert launches(args) == []


@pytest.mark.parametrize("offset", [-300, 300])
def test_p8_clock_offset_exposes_a_wall_clock_countdown_regression(
    port, tmp_path, gate_guest, offset
):
    """Counterfactual: the same harness must expose expiry arithmetic using .NET UTC.

    Change only the display expression, keep the real requests/wait/schema gate.
    With a no-op clock shim this prints 90 and this test fails.
    """
    service, args = gate_guest
    service.posts = [lambda: start_status(
        phase="readiness", go=None, launch_authorized=False,
        remaining_s=89.4, deadline=time.time() + 89.4)]
    service.default = 503, {"error": "end counterfactual attempt"}
    launcher = gate_launcher(port, True)
    original = b"Write-Host 'Waiting for the host...'"
    assert launcher.count(original) == 1
    mutated = launcher.replace(original, b"Write-Host (([Math]::Ceiling("
        b"$status.deadline - [DateTimeOffset]::UtcNow.ToUnixTimeSeconds())).ToString() + ' seconds remaining')")
    done = execute_gate(mutated, tmp_path, service, wall_offset_s=offset)
    assert done.returncode == 1, (done.stdout, done.stderr)
    displayed = int(re.search(rb'(-?\d+) seconds remaining', done.stdout).group(1))
    assert 70 - offset <= displayed <= 100 - offset, done.stdout
    assert len(service.calls) == 2 and launches(args) == []


BAD_STATUSES = [
    b"not json", b"null", b"[]", b'{"launch_authorized":true}',
    [start_status()], start_status(side=["B"]), start_status(lobby_id=["a" * 32]),
    start_status(side="A"), start_status(lobby_id="d" * 32),
    start_status(launch_authorized="true"), start_status(timeout_latched="false"),
    start_status(explicit_ready=False), start_status(phase="readiness"),
    start_status(phase="terminated"), start_status(timeout_latched=True),
    start_status(phase="complete"), start_status(go=None), start_status(go=""),
    start_status(launch_authorized=False),
    start_status(go=42), start_status(go="not-a-go"),
    start_status(remaining_s=-1),
    start_status(remaining_s="90"), start_status(remaining_s=float("nan")),
    start_status(deadline=None), start_status(go_poll_s=0),
    start_status(remaining_s=True), start_status(remaining_s=float("inf")),
    start_status(go_request_timeout_s=0), start_status(go_poll_s=True),
    start_status(degraded=True), start_status(timeout_missing=["A"]),
    {key: value for key, value in start_status().items() if key != "launch_authorized"},
    start_status(unexpected=True),
    (200, start_status(), {"Content-Type": "text/plain"}),
    start_status(degraded_causes=["broken"]), start_status(degraded_causes=[{"cause": None}]),
    start_status(degraded_causes=[{"cause": "timeout_continuation", "missing": "B", "phase": "arrival"}]),
    start_status(pending_decision={"cause": "legacy_bypass"}),
    # Duplicate authority claims and permissive JSON extensions are not well-formed JSON.
    json.dumps(start_status()).replace('"launch_authorized": true',
                                      '"launch_authorized": false, "launch_authorized": true').encode(),
    (json.dumps(start_status())[:-1] + ',}').encode(),
    (403, {"ok": False, "error": "invitation_mismatch"}),
    (410, {"ok": False, "error": "invitation_expired"}),
    (503, {"ok": False, "error": "start_unavailable"}),
    (408, {"ok": False, "error": "request_timeout"}),
    (302, start_status(), {"Location": "/redirect"}),
    json.dumps(start_status()).replace('"remaining_s": 90', '"remaining_s": 010').encode(),
    json.dumps(start_status()).replace('"remaining_s": 90', '"remaining_s": \u00a090').encode(),
    b" " * 65537,
    json.dumps(start_status()).replace('"go":', '"\\u0067o": null, "go":').encode(),
]

# Every field name matters; a count-only check cannot detect a substituted field.
BAD_STATUSES += [
    {key: value for key, value in start_status().items() if key != missing}
    for missing in start_status() if missing != "launch_authorized"
]
BAD_STATUSES += [start_status(**{key: value})
    for key in ("deadline", "remaining_s", "go_poll_s", "go_request_timeout_s")
    for value in (None, "90", True, float("nan"), float("inf"), -1)]
BAD_STATUSES += [start_status(**{key: 1}) for key in (
    "explicit_ready", "implicit_ready", "connected", "deadline_expired", "timeout_latched",
    "degraded", "start_eligible", "launch_authorized")]
BAD_STATUSES += [
    start_status(lobby_id="A" * 32), start_status(go="C" * 32),
    start_status(go="c" * 32 + "\n"), start_status(go="c" * 31),
    start_status(phase="unknown"), start_status(phase="idle"),
    start_status(deadline_expired=True),
    start_status(deadline_expired="false"),
    start_status(implicit_ready=True), start_status(start_eligible=True),
    start_status(timeout_missing=None), start_status(timeout_missing="A"),
    start_status(deadline_expired=True, remaining_s=0, timeout_missing=["B", "A"]),
    start_status(deadline_expired=True, remaining_s=0, timeout_missing=["A", "A"]),
    start_status(deadline_expired=True, remaining_s=0, timeout_missing=[True]),
    start_status(degraded_causes={"cause": "legacy_bypass", "side": "A"}),
    start_status(degraded_causes=[{"cause": "legacy_bypass", "side": "A"}]),
    start_status(degraded=True, degraded_causes=[{"cause": "unknown", "side": "A"}]),
    start_status(degraded=True, degraded_causes=[{"cause": "legacy_bypass", "side": "a"}]),
    start_status(degraded=True, degraded_causes=[{"cause": "legacy_bypass", "side": "A", "extra": 1}]),
    start_status(degraded=True, degraded_causes=[{"cause": "legacy_bypass", "wrong": "A"}]),
    start_status(degraded=True, degraded_causes=[
        {"cause": "timeout_continuation", "phase": "unknown", "missing": ["A"]}]),
    start_status(degraded=True, degraded_causes=[
        {"cause": "timeout_continuation", "phase": "arrival", "missing": ["A", "A"]}]),
    start_status(degraded=True, degraded_causes=[
        {"cause": "timeout_continuation", "phase": "readiness", "missing": ["B", "A"]}]),
    start_status(degraded=True, degraded_causes=[
        {"cause": "timeout_continuation", "phase": "readiness", "wrong": ["A"]}]),
    start_status(pending_decision={"cause": "legacy_bypass", "side": "A"}),
    start_status(phase="readiness", go=None, launch_authorized=False, degraded=True,
        degraded_causes=[{"cause": "legacy_bypass", "side": "A"}],
        pending_decision={"cause": "legacy_bypass", "side": "A", "extra": True}),
    start_status(phase="readiness", go=None, launch_authorized=False,
                 pending_decision={"cause": "timeout", "phase": "readiness", "missing": ["A"]}),
    start_status(phase="readiness", go=None, launch_authorized=False,
                 pending_decision={"cause": "legacy_bypass", "extra": "A"}),
    start_status(phase="readiness", go=None, launch_authorized=False, start_eligible=True),
    start_status(phase="readiness", go=None, launch_authorized=False, explicit_ready=False),
    start_status(phase="arrival", go=None, launch_authorized=False),
    {**{key: value for key, value in start_status().items() if key != "connected"}, "Connected": False},
    # Multiple roots, comments, trailing data and nested escaped duplicates.
    json.dumps(start_status()).encode() + b' {}',
    json.dumps(start_status()).encode() + b' true',
    json.dumps(start_status()).replace('"side":', '/*comment*/"side":').encode(),
    json.dumps(start_status(degraded=True, degraded_causes=[
        {"cause": "legacy_bypass", "side": "A"}])).replace(
            '"cause": "legacy_bypass"', '"cause": "legacy_bypass", "\\u0063ause": "legacy_bypass"').encode(),
]


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("operation", ["ready", "status"])
@pytest.mark.parametrize("reply", BAD_STATUSES)
def test_p8_bad_response_never_launches(port, tmp_path, gate_guest, check, operation, reply):
    service, args = gate_guest
    service.default = (503, {"error": "unexpected extra request"})
    if operation == "ready":
        service.posts = [reply]
    else:
        service.posts = [start_status(phase="readiness", go=None, launch_authorized=False)]
        service.gets = [reply]
    mod, before = posix_guest_mod(tmp_path)
    done = execute_gate(gate_launcher(port, check, go_poll_s=0.01), tmp_path, service)
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert launches(args) == []
    assert b"host" in done.stdout.lower()
    assert b"new file" in done.stdout.lower() or b"reopen" in done.stdout.lower()
    assert mod_fingerprint(mod) == before
    assert len(service.calls) == (1 if operation == "ready" else 2)


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("operation", ["ready", "status"])
@pytest.mark.parametrize("changes", [
    # Projection can cross the deadline after expiration was reconciled.
    {"remaining_s": 0, "deadline_expired": False},
    {"remaining_s": 0, "deadline_expired": True, "timeout_missing": ["A", "B"]},
    {"connected": True, "launch_authorized": False, "go": None},
    # Timeout sides are historical snapshots, even if this side is now connected.
    {"remaining_s": 0, "deadline_expired": True, "timeout_missing": ["B"], "connected": True},
    {"remaining_s": 0, "deadline_expired": True, "timeout_missing": []},
    {"degraded": True, "degraded_causes": [
        {"cause": "timeout_continuation", "phase": "arrival", "missing": ["A", "B"]}]},
    {"degraded": True, "degraded_causes": [
        {"cause": "timeout_continuation", "phase": "arrival", "missing": []}]},
    {"connected": True, "implicit_ready": True, "degraded": True,
     "degraded_causes": [{"cause": "legacy_bypass", "side": "B"}]},
])
def test_p9_valid_contract2_authorizes_once(port, tmp_path, gate_guest, check, operation, changes):
    service, args = gate_guest
    mod, before = posix_guest_mod(tmp_path)
    reply = start_status(**changes)
    if operation == "ready":
        service.posts = [reply]
        service.gets = [reply]
    else:
        service.posts = [start_status(phase="readiness", go=None, launch_authorized=False)]
        service.gets = [reply]
    done = execute_gate(gate_launcher(port, check, go_poll_s=0.01), tmp_path, service)
    if changes.get("connected"):
        assert done.returncode == 1 and b"already connected" in done.stdout
        assert launches(args) == []
        assert mod_fingerprint(mod) == before
        return
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert launches(args) == [f"-nosteam +connect {ADDRESS}:{port} +password {PASSWORD}"]
    assert [call[0] for call in service.calls] == ["POST", "GET"]
    assert len(service.request_headers) == len(service.calls)
    for headers in service.request_headers:
        assert [(key.lower(), value) for key, value in headers
                if key.lower() == "x-pzduel-start-contract"] == [("x-pzduel-start-contract", "2")]


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("operation", ["ready", "status"])
def test_p9_old_service_gives_file_service_compatibility_guidance(
    port, tmp_path, gate_guest, check, operation
):
    service, args = gate_guest
    assert len(legacy_start_status()) == 18 and len(start_status()) == 19
    if operation == "ready":
        service.posts = [legacy_start_status()]
    else:
        service.posts = [start_status(phase="readiness", go=None, launch_authorized=False)]
        service.gets = [legacy_start_status()]
    done = execute_gate(gate_launcher(port, check), tmp_path, service)
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert launches(args) == []
    assert b"compatible" in done.stdout.lower() and b"service" in done.stdout.lower()
    assert b"new file" in done.stdout.lower() and b"host" in done.stdout.lower()


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("operation", ["ready", "status"])
@pytest.mark.parametrize("reply", [
    {}, {"unexpected": True}, {"launch_authorized": True},
    legacy_start_status(unexpected=True),
    {**{key: value for key, value in legacy_start_status().items() if key != "connected"},
     "Connected": False},
])
def test_p9_malformed_object_is_not_reported_as_an_old_service(
    port, tmp_path, gate_guest, check, operation, reply
):
    service, args = gate_guest
    if operation == "ready":
        service.posts = [reply]
    else:
        service.posts = [start_status(phase="readiness", go=None, launch_authorized=False)]
        service.gets = [reply]
    mod, before = posix_guest_mod(tmp_path)
    done = execute_gate(gate_launcher(port, check, go_poll_s=0.01), tmp_path, service)
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert b"invalid response" in done.stdout.lower()
    assert b"compatible contract-2" not in done.stdout.lower()
    assert launches(args) == [] and mod_fingerprint(mod) == before
    assert len(service.calls) == (1 if operation == "ready" else 2)


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("operation", ["ready", "status"])
@pytest.mark.parametrize("expired", [False, True], ids=["deadline-race", "expired"])
def test_p9_zero_remaining_readiness_keeps_polling_until_host_continues(
    port, tmp_path, gate_guest, check, operation, expired
):
    service, args = gate_guest
    mod, before = posix_guest_mod(tmp_path)

    def pending(deadline_expired):
        def reply():
            assert launches(args) == [] and mod_fingerprint(mod) == before
            return start_status(phase="readiness", go=None, launch_authorized=False,
                remaining_s=0, deadline_expired=deadline_expired,
                timeout_missing=["A"] if deadline_expired else [])
        return reply

    service.posts = [pending(expired)] if operation == "ready" else [
        start_status(phase="readiness", go=None, launch_authorized=False)]
    service.gets = ([] if operation == "ready" else [pending(expired)]) + [
        pending(True), pending(True),
        start_status(remaining_s=0, deadline_expired=True, timeout_missing=["A", "B"],
            degraded=True, degraded_causes=[
                {"cause": "timeout_continuation", "phase": "readiness", "missing": ["A"]}]),
    ]
    done = execute_gate(gate_launcher(port, check, go_poll_s=0.05), tmp_path, service)
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert launches(args) == [f"-nosteam +connect {ADDRESS}:{port} +password {PASSWORD}"]
    assert [call[0] for call in service.calls] == ["POST"] + ["GET"] * (
        3 if operation == "ready" else 4)
    # A zero service window must neither spin nor create a zero request timeout.
    intervals = [b[3] - a[3] for a, b in zip(service.calls[1:], service.calls[2:])]
    assert all(gap >= 0.04 for gap in intervals), intervals
    assert b"Waiting for the host" in done.stdout
    assert b"timed out" not in done.stdout and b"reopen" not in done.stdout.lower()
    assert mod_fingerprint(mod) == mod_fingerprint(MOD_SRC)


@pytest.mark.parametrize("check", [False, True])
def test_p9_pending_bypass_waits_for_real_approval(port, tmp_path, gate_guest, check):
    service, args = gate_guest
    cause = {"cause": "legacy_bypass", "side": "A"}
    service.posts = [start_status(phase="readiness", go=None, launch_authorized=False,
        pending_decision=cause, degraded=True, degraded_causes=[cause])]
    service.gets = [start_status(degraded=True, degraded_causes=[cause])]
    done = execute_gate(gate_launcher(port, check, go_poll_s=0.01), tmp_path, service)
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert len(launches(args)) == 1 and [call[0] for call in service.calls] == ["POST", "GET"]


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("operation", ["ready", "status"])
@pytest.mark.parametrize("part", ["headers", "body"])
def test_p8_each_request_has_the_configured_bound(port, tmp_path, gate_guest, check, operation, part):
    service, args = gate_guest
    stalled_calls = []

    def stalled():
        stalled_calls.append(service.calls[-1])
        if part == "body":
            return DelayedBody(start_status())
        service.stopping.wait(8)
        return start_status()

    if operation == "ready":
        service.posts = [stalled]
    else:
        service.posts = [start_status(phase="readiness", go=None, launch_authorized=False)]
        service.gets = [stalled]
    done = execute_gate(gate_launcher(port, check, go_poll_s=0.25,
                                      go_request_timeout_s=2),
                        tmp_path, service)
    assert done.returncode == 1, (done.stdout, done.stderr)
    # Measure from receipt, excluding interpreter startup on a loaded Windows runner.
    elapsed = time.monotonic() - service.calls[-1][3]
    assert len(service.calls) == (1 if operation == "ready" else 2)
    assert stalled_calls == [service.calls[-1]], "the timed request must reach the stalled reply"
    assert service.ready and service.body_missing == []
    assert 1.8 <= elapsed < 3.5, elapsed
    assert launches(args) == []
    assert b"reopen" in done.stdout.lower() and b"host" in done.stdout.lower()


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("operation", ["ready", "status"])
def test_p8_refused_connection_does_not_launch(port, tmp_path, gate_guest, check, operation):
    service, args = gate_guest
    mod, before = posix_guest_mod(tmp_path)

    def disconnect():
        service.server.shutdown()
        service.server.server_close()
        return start_status(phase="readiness", go=None, launch_authorized=False)

    if operation == "ready":
        disconnect()
    else:
        service.posts = [disconnect]
    done = execute_gate(gate_launcher(port, check), tmp_path, service)
    assert_guest_failure(done, args, mod, before)
    assert stages_of(tmp_path) == []


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("failure", ["payload", "installation", "missing-game"])
def test_p8_local_failure_leaves_readiness_false(port, tmp_path, gate_guest, check, failure):
    service, args = gate_guest
    launcher = gate_launcher(port, check)
    if failure == "payload":
        launcher = alter_payload(launcher)
    elif failure == "installation":
        mods = tmp_path / "profile" / "Zomboid" / "mods"
        mods.parent.mkdir(parents=True)
        mods.write_text("a file blocks installation")
    else:
        next(tmp_path.rglob("ProjectZomboid64.exe")).unlink()
    done = execute_gate(launcher, tmp_path, service, elapsed_clock={})
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert not service.ready and service.calls == []
    assert launches(args) == []
    assert b"ERROR:" in done.stdout
    assert elapsed_events(done, "start") == []


def test_p8_wrong_optional_code_precedes_installation_readiness_and_launch(
    port, tmp_path, gate_guest
):
    service, args = gate_guest
    mod, before = posix_guest_mod(tmp_path)
    done = run_embedded_check(gate_launcher(port, True), "0" * 16, tmp_path, service=service,
                              elapsed_clock={})
    assert done.returncode == 1
    assert CODE_REFUSED in done.stdout
    assert not service.ready and service.calls == [] and launches(args) == []
    assert mod_fingerprint(mod) == before and stages_of(tmp_path) == []
    assert elapsed_events(done, "start") == []


@pytest.mark.parametrize("check", [False, True])
def test_p8_side_a_can_retrieve_its_current_go(port, tmp_path, gate_guest, check):
    _, args = gate_guest
    with StartService(side="A") as service:
        done = execute_gate(gate_launcher(port, check, side="A"), tmp_path, service)
        assert done.returncode == 0, (done.stdout, done.stderr)
        assert launches(args) == [f"-nosteam +connect {ADDRESS}:{port} +password {PASSWORD}"]
        assert [call[0] for call in service.calls] == ["POST", "GET"]


@pytest.mark.parametrize("check", [False, True])
def test_p8_timeout_reopen_and_continuation_then_stale_saved_file(
    port, tmp_path, gate_guest, check
):
    service, args = gate_guest
    launcher = gate_launcher(port, check, go_poll_s=0.05)
    service.posts = [start_status(phase="readiness", go=None, launch_authorized=False)]
    service.gets = [start_status(phase="readiness", go=None, launch_authorized=False,
        remaining_s=0, deadline_expired=True, timeout_missing=["A"]),
        start_status(remaining_s=0, deadline_expired=True, timeout_missing=["A", "B"])]
    done = execute_gate(launcher, tmp_path, service)
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert service.ready
    assert launches(args) == [f"-nosteam +connect {ADDRESS}:{port} +password {PASSWORD}"]
    assert [call[0] for call in service.calls] == ["POST", "GET", "GET"]
    assert b"Waiting for the host" in done.stdout
    assert b"reopen" not in done.stdout.lower()
    # The saved current-lobby bytes become invalid on rematch, despite retained credentials.
    service.default = (410, {"ok": False, "error": "invitation_expired"})
    done = execute_gate(launcher, tmp_path, service)
    assert done.returncode == 1
    assert len(launches(args)) == 1
    assert b"new file" in done.stdout.lower() and b"optional code" in done.stdout.lower()


@pytest.mark.parametrize("check", [False, True])
def test_p8_nonprogressing_service_has_a_bounded_attempt(port, tmp_path, gate_guest, check):
    service, args = gate_guest
    service.default = start_status(phase="readiness", go=None, launch_authorized=False,
                                  go_poll_s=0.02)
    done = execute_gate(gate_launcher(port, check, guest_wait_s=0.2, go_poll_s=0.05),
                        tmp_path, service, elapsed_clock={})
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert launches(args) == []
    assert [call[0] for call in service.calls] == ["POST"] + ["GET"] * 4
    assert [event["elapsed"] for event in elapsed_events(done, "response")] == pytest.approx(
        [0, 0, .05, .1, .15])
    assert b"guest wait limit" in done.stdout.lower()
    assert b"reopen this file" in done.stdout.lower() and b"host" in done.stdout.lower()


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("poll_s", [3600, 1e10])
@pytest.mark.parametrize("bound", ["poll", "remaining", "attempt"])
def test_p8_response_poll_cannot_enlarge_wait_bounds(
    port, tmp_path, gate_guest, check, poll_s, bound
):
    service, args = gate_guest
    timing = {"go_poll_s": 0.05, "guest_wait_s": 0.2,
              "go_timeout_s": 0.01 if bound == "attempt" else 1}
    remaining = 0.000001 if bound == "remaining" else 90
    service.default = start_status(phase="readiness", go=None, launch_authorized=False,
                                  remaining_s=remaining, go_poll_s=poll_s)
    done = execute_gate(gate_launcher(port, check, **timing), tmp_path, service, elapsed_clock={})
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert [call[0] for call in service.calls] == ["POST"] + ["GET"] * 4
    assert launches(args) == []
    assert [event["elapsed"] for event in elapsed_events(done, "response")] == pytest.approx(
        [0, 0, .05, .1, .15])
    assert b"guest wait limit" in done.stdout.lower()
    assert b"reopen this file" in done.stdout.lower() and b"host" in done.stdout.lower()


@pytest.mark.parametrize("check", [False, True])
def test_p8_tiny_response_poll_cannot_enlarge_request_budget(port, tmp_path, gate_guest, check):
    service, args = gate_guest
    service.default = start_status(phase="readiness", go=None, launch_authorized=False,
                                   go_poll_s=1e-10)

    done = execute_gate(gate_launcher(port, check, guest_wait_s=0.2, go_poll_s=0.05),
                        tmp_path, service, elapsed_clock={})
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert launches(args) == []
    assert [call[0] for call in service.calls] == ["POST"] + ["GET"] * 4
    assert [event["elapsed"] for event in elapsed_events(done, "response")] == pytest.approx(
        [0, 0, .05, .1, .15])
    assert b"guest wait limit" in done.stdout.lower()
    assert b"reopen this file" in done.stdout.lower() and b"host" in done.stdout.lower()


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("bound", ["request", "remaining", "attempt"])
def test_p8_response_request_timeout_cannot_enlarge_wait_bounds(
    port, tmp_path, gate_guest, check, bound
):
    service, args = gate_guest
    timing = {"go_poll_s": 0.01, "go_request_timeout_s": 0.2, "guest_wait_s": 1,
              "go_timeout_s": 0.01}
    if bound == "attempt":
        timing.update(guest_wait_s=0.2, go_request_timeout_s=1)
    remaining = 0.000001 if bound == "remaining" else 90
    service.posts = [start_status(phase="readiness", go=None, launch_authorized=False,
                                  remaining_s=remaining, go_request_timeout_s=1e10)]
    service.gets = [DelayedBody(start_status())]
    done = execute_gate(gate_launcher(port, check, **timing), tmp_path, service, elapsed_clock={})
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert len(service.calls) == 2 and launches(args) == []
    assert service.ready and service.body_missing == []
    assert elapsed_events(done, "response")[0]["timeout"] == pytest.approx(0.2)
    assert 0.15 <= time.monotonic() - service.calls[-1][3] < 1.2
    assert b"reopen this file" in done.stdout.lower() and b"host" in done.stdout.lower()


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("payload", [b"bad base64!", base64.b64encode(b"[]"),
    base64.b64encode(b'{"go_poll_s":0}'),
    base64.b64encode(json.dumps({**INVITATION, "go_poll_s": -1}).encode())])
def test_p8_invalid_context_precedes_local_preparation(port, tmp_path, gate_guest, check, payload):
    service, args = gate_guest
    lines = lines_of(gate_launcher(port, check))
    index = lines.index(guest_launcher.DATA_MARK.encode()) + 2
    lines[index] = b"::PZDUEL-WAIT " + payload
    damaged = CRLF.join(lines) + CRLF
    done = execute_gate(damaged, tmp_path, service)
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert b"damaged" in done.stdout
    assert not service.ready and service.calls == [] and launches(args) == []
    assert not (tmp_path / "profile" / "Zomboid").exists()


@pytest.mark.parametrize("check", [False, True])
def test_p15_executed_launcher_fixture_changes_only_loopback_data(port, check):
    original = gate_launcher(port, check)
    with StartService() as service:
        routed = service.launcher(original)
        context = context_of(routed)
        for key in ("ready_url", "status_url"):
            assert context[key] == service.origin + urlsplit(INVITATION[key]).path
        assert f"{JOIN_MARK} {ADDRESS} {port} {PASSWORD}".encode() in lines_of(routed)
        # Every script/mod byte stays covered by the existing executable tests.
        changed = [(old, new) for old, new in zip(lines_of(original), lines_of(routed)) if old != new]
        assert len(lines_of(original)) == len(lines_of(routed))
        assert len(changed) == 1
        assert changed[0][0].startswith(b"::PZDUEL-WAIT ")
        assert context_of(original)["ready_url"].startswith(f"http://{ADDRESS}:")
        assert service.calls == []


# P20: real peer closure on both operating systems, plus portable Windows error probes.
def ready_request(body, *, length=None, method="POST"):
    route = "ready" if method == "POST" else "start"
    return (f"{method} /{'b' * 32}/{route} HTTP/1.1\r\nHost: localhost\r\n"
            f"Content-Type: application/json\r\nContent-Length: "
            f"{len(body) if length is None else length}\r\n\r\n").encode() + body


READY_BODY = json.dumps({"side": "B", "lobby_id": "a" * 32}).encode()


@pytest.mark.parametrize("method", ["POST", "GET"])
@pytest.mark.parametrize("close", ["fin", "reset"])
def test_p20_client_closing_without_reading_is_aborted(method, close):
    client_closed = threading.Event()
    reply_entered = threading.Event()

    def reply():
        reply_entered.set()
        assert client_closed.wait(5), "client did not close"
        return b"x" * (1024 * 1024)  # Exceed the socket buffer even after an orderly FIN.

    with StartService() as service:
        service.default = reply
        with socket.create_connection(("127.0.0.1", service.server.server_port), timeout=5) as peer:
            peer.sendall(ready_request(READY_BODY if method == "POST" else b"", method=method))
            assert reply_entered.wait(5), "server did not receive the request"
            if close == "reset":
                linger = struct.pack("hh" if os.name == "nt" else "ii", 1, 0)
                peer.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
            else:
                peer.shutdown(socket.SHUT_RDWR)
        client_closed.set()

    assert service.errors == []
    assert service.body_missing == []
    assert len(service.calls) == 1
    assert len(service.aborted) == 1
    assert service.aborted[0]["phase"] in ("response_headers", "response_body")
    assert service.aborted[0]["reason"]
    assert service.ready == (method == "POST")


@pytest.mark.parametrize("body", [b"", READY_BODY[:12]])
@pytest.mark.parametrize("end", ["eof", "timeout"])
def test_p20_incomplete_ready_body_is_reported_without_readiness(body, end):
    service = StartService()
    with pytest.raises(AssertionError, match="incomplete readiness request body"):
        with service:
            service.posts = [start_status()]
            with socket.create_connection(("127.0.0.1", service.server.server_port), timeout=5) as peer:
                peer.sendall(ready_request(body, length=len(READY_BODY)))
                if end == "eof":
                    peer.shutdown(socket.SHUT_WR)
                # Leave scheduling headroom beyond the server's 3 s body read timeout.
                peer.settimeout(30)
                assert peer.recv(1) == b""

    assert service.errors == []
    assert not service.ready and len(service.posts) == 1
    assert len(service.aborted) == (1 if end == "eof" else 0)
    if end == "eof":
        assert service.aborted[0]["phase"] == "request_body"
    reason = ("EOF before Content-Length bytes arrived" if end == "eof"
              else "TimeoutError: timed out")
    assert service.body_missing == [{
        "path": "/" + "b" * 32 + "/ready", "expected": len(READY_BODY), "received": len(body),
        "reason": reason,
    }]


@pytest.mark.parametrize("body", [
    b"not json", b"",
    json.dumps({"side": "A", "lobby_id": "a" * 32}).encode(),
    json.dumps({"side": "B", "lobby_id": "d" * 32}).encode(),
])
def test_p20_ready_body_validation_is_not_swallowed(body):
    # A complete invalid JSON document or wrong authority remains a harness failure.
    # Empty HTTP bodies are explicitly reported as missing, never parsed as JSON.
    service = StartService()
    with pytest.raises(AssertionError):
        with service:
            with socket.create_connection(("127.0.0.1", service.server.server_port), timeout=5) as peer:
                peer.sendall(ready_request(body))
                assert peer.recv(1) == b""
    assert not service.ready
    assert service.aborted == []
    if body:
        assert len(service.errors) == 1 and service.body_missing == []
    else:
        assert service.errors == []
        assert service.body_missing[0]["reason"] == "empty or absent Content-Length"


@pytest.mark.parametrize("kind", ["aborted", "reset", "pipe", "winerror-10053", "winerror-10054",
                                      "errno-10053", "errno-10054", "other-oserror", "callback"])
@pytest.mark.parametrize("phase", ["response_headers", "response_body"])
def test_p20_only_socket_disconnects_are_tolerated(monkeypatch, kind, phase):
    errors = {"aborted": ConnectionAbortedError(), "reset": ConnectionResetError(),
              "pipe": BrokenPipeError(), "callback": BrokenPipeError("reply callback bug"),
              "other-oserror": OSError(errno.EINVAL, "bad response writer")}
    if kind.startswith("winerror-"):
        error = OSError("Windows peer closed")
        error.winerror = int(kind.split("-")[1])
    elif kind.startswith("errno-"):
        error = OSError(int(kind.split("-")[1]), "Windows peer closed")
    else:
        error = errors[kind]
    sendall = socket.socket.sendall

    def fail_response(sock, data, *args, **kwargs):
        if data.startswith(b"HTTP/" if phase == "response_headers" else b'{"side":'):
            raise error
        return sendall(sock, data, *args, **kwargs)

    def broken_reply():
        raise error

    monkeypatch.setattr(socket.socket, "sendall", fail_response)
    service = StartService()
    if kind == "callback":
        service.default = broken_reply
    fails = kind in ("other-oserror", "callback")
    with pytest.raises(AssertionError) if fails else nullcontext():
        with service:
            with socket.create_connection(("127.0.0.1", service.server.server_port), timeout=5) as peer:
                peer.sendall(ready_request(READY_BODY))
                received = b""
                while chunk := peer.recv(4096):
                    received += chunk
                assert b'{"side":' not in received
    assert service.ready and service.body_missing == []
    assert len(service.errors) == int(fails)
    assert len(service.aborted) == int(not fails)
    if not fails:
        assert service.aborted[0]["phase"] == phase


def test_guest_interruption_keeps_previous_mod(tmp_path):
    """exit quitte le try sans catch mais exécute finally, comme une interruption."""
    shell = shutil.which("powershell.exe" if os.name == "nt" else "pwsh")
    if not shell:
        pytest.skip("PowerShell absent")
    target = tmp_path / "Zomboid" / "mods" / MOD_ID
    target.mkdir(parents=True)
    (target / "original").write_bytes(b"old")
    script = guest_launcher.POWERSHELL_DIRECT.replace("$stage = $null", """
function Find-Client { 'fake.exe' }
function Read-Join { 'example' }
function Read-Context { 'dummy' }
function Write-Mod([string[]]$Lines, [int]$Data, [string]$Root) {
    [void][IO.Directory]::CreateDirectory($Root)
}
function Wait-Go { 'fake' }
function Get-ClientIds { 1 }
function Start-Client { }
function Wait-Client { exit 42 }
$stage = $null""")
    # Use a file to stay within the Windows command line length limit.
    path = tmp_path / "interrupted.ps1"
    path.write_text(script, encoding="ascii")
    done = subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(path), "::PZDUEL-DATA"],
        env={**os.environ, "USERPROFILE": str(tmp_path)}, timeout=30,
    )
    assert done.returncode == 42
    stage, = (tmp_path / "Zomboid").glob(f".{MOD_ID}-*")
    assert (stage / "previous" / "original").read_bytes() == b"old"
