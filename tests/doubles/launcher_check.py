"""Exécute le vrai contrôle embarqué du `.bat`, sans `cmd` : son `-Command` tel quel, par `pwsh`.

`pwsh` est livré sur `ubuntu-latest` et `windows-latest`. Sans lui, le test est sauté : un équivalent
Python du contrôle ne prouverait que lui-même.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import traceback
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from urllib.parse import urlsplit

import pytest

CODE_REFUSED = b"This is not the code of this file."
COMMAND = re.compile(rb'-Command "(.*)"\r\n')
RUN_TIMEOUT_S = 60
LEGACY_REVISION = "aa8681f883b7e640a14388a164acd2dd0f1d6c5e"
LEGACY_OBJECT = LEGACY_REVISION + ":service/guest_launcher.py"
LEGACY_SOURCE_SHA256 = "14a247d2da22287b0d35238808edbc0d9c1788ced1eb144ea3da26c16437ef56"


def load_legacy_generator():
    """Read the fixed git object, never import or fall back to today's generator."""
    root = Path(__file__).resolve().parents[2]
    try:
        result = subprocess.run(["git", "show", LEGACY_OBJECT], cwd=root,
                                capture_output=True, check=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(f"Required launcher history unavailable: {LEGACY_OBJECT}; "
                           "use a full-history checkout") from error
    digest = hashlib.sha256(result.stdout).hexdigest()
    if digest != LEGACY_SOURCE_SHA256:
        raise AssertionError(f"Historical launcher source digest mismatch: {LEGACY_OBJECT}")
    module = ModuleType("phase4_guest_launcher")
    module.__file__ = LEGACY_OBJECT
    exec(compile(result.stdout, LEGACY_OBJECT, "exec"), module.__dict__)
    return module


def client_aborted(error):
    """Only peer disconnects, including Windows errors exposed as plain OSError."""
    return isinstance(error, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)) or (
        isinstance(error, OSError) and
        (getattr(error, "winerror", None) in (10053, 10054) or error.errno in (10053, 10054))
    )


def offset_wall_clock(command, seconds):
    """Instrument wall-clock reads at evaluation, leaving the served/hash-checked bytes intact.

    Instrument .NET member reads as well as Get-Date. The probes use the same AST
    transformation as the launcher, making a no-op clock override observable in tests.
    No HTTP, sleep, validation or readiness function is replaced.
    """
    bootstrap = r"""
function Set-TestWallClock([string]$Source) {
    $tokens = $null; $errors = $null
    $ast = [Management.Automation.Language.Parser]::ParseInput($Source, [ref]$tokens, [ref]$errors)
    $reads = $ast.FindAll({ param($node)
        $node -is [Management.Automation.Language.MemberExpressionAst] -and $node.Static -and
        $node.Expression -is [Management.Automation.Language.TypeExpressionAst] -and
        $node.Expression.TypeName.FullName -imatch '^(System\.)?DateTime(Offset)?$' -and
        $node.Member.Value -iin @('Now', 'UtcNow', 'Today')
    }, $true) | Sort-Object { $_.Extent.StartOffset } -Descending
    foreach ($read in $reads) {
        $extent = $read.Extent
        $Source = $Source.Remove($extent.StartOffset, $extent.EndOffset - $extent.StartOffset).Insert(
            $extent.StartOffset, '(' + $extent.Text + ').AddSeconds(OFFSET)')
    }
    $Source
}
function Get-Date { ([System.DateTime]::Now).AddSeconds(OFFSET) }
$probe = @'
Write-Host ('TEST-CLOCK: ' + ([DateTimeOffset]([DateTime]::UtcNow)).ToUnixTimeSeconds())
Write-Host ('TEST-CLOCK: ' + ([DateTimeOffset]([System.DateTime]::Now)).ToUnixTimeSeconds())
Write-Host ('TEST-CLOCK: ' + [DateTimeOffset]::UtcNow.ToUnixTimeSeconds())
Write-Host ('TEST-CLOCK: ' + [System.DateTimeOffset]::Now.ToUnixTimeSeconds())
Write-Host ('TEST-CLOCK: ' + ([DateTimeOffset](Get-Date)).ToUnixTimeSeconds())
'@
& ([ScriptBlock]::Create((Set-TestWallClock $probe)))
""".replace("OFFSET", str(seconds))
    source = "$l[($b+1)..($e-1)] -join [Environment]::NewLine"
    assert command.count(source) == 1
    return bootstrap + command.replace(source, f"(Set-TestWallClock ({source}))")


def control_elapsed_clock(command, options):
    """Change only Stopwatch reads/creation and Wait-Go's sleep dependency at evaluation.

    HTTP, validation, the wait loop and native launch execute from the generated file.
    Probe records expose elapsed reads, completed responses and actual HTTP timeout values.
    Decimal accumulation keeps exact fractional test boundaries reproducible.
    """
    bootstrap = r"""
$script:TestTiming = ConvertFrom-Json 'OPTIONS'
$script:TestElapsed = [decimal]0
$script:TestResponses = New-Object 'Collections.Generic.HashSet[object]'
$script:TestValidations = New-Object 'Collections.Generic.HashSet[object]'
function Write-TestElapsed($Event) {
    Write-Host ('TEST-ELAPSED: ' + ($Event | ConvertTo-Json -Compress))
}
function New-TestClock {
    $script:TestElapsed = [decimal]0
    $script:TestLastTicks = 0
    $script:TestAttemptClock = [Diagnostics.Stopwatch]::StartNew()
    Write-TestElapsed @{event='start'; elapsed=0}
    $script:TestAttemptClock
}
function Get-TestElapsed($Clock) {
    $ticks = $Clock.ElapsedTicks
    if (-not [object]::ReferenceEquals($Clock, $script:TestAttemptClock) -or
        -not $Clock.IsRunning -or $ticks -lt $script:TestLastTicks) {
        throw 'TEST attempt clock was replaced, stopped or reset'
    }
    $script:TestLastTicks = $ticks
    $caller = (Get-PSCallStack)[2].FunctionName
    if ($caller -eq 'Read-StartResponse' -and $null -ne $response -and
        $script:TestResponses.Add($response)) {
        $script:TestElapsed += [decimal]$script:TestTiming.response_s
        $script:TestElapsed += [decimal]$script:TestTiming.PSObject.Properties[('response_' + $Method + '_s')].Value
        $script:TestLastMethod = $Method
        Write-TestElapsed @{event='response'; method=$Method; elapsed=$script:TestElapsed;
            timeout=$http.Timeout.TotalSeconds}
    }
    if ($caller -eq 'Start-Client') {
        $script:TestElapsed += [decimal]$script:TestTiming.before_spawn_s
    }
    if ($caller -eq 'Wait-Go' -and $null -ne $status -and
        $script:TestValidations.Add($status)) {
        $script:TestElapsed += [decimal]$script:TestTiming.PSObject.Properties[
            ('validation_' + $script:TestLastMethod + '_s')].Value
    }
    Write-TestElapsed @{event='read'; caller=$caller; elapsed=$script:TestElapsed}
    [double]$script:TestElapsed
}
function Wait-TestAttempt([double]$Milliseconds) {
    Write-TestElapsed @{event='sleep'; elapsed=$script:TestElapsed; seconds=$Milliseconds / 1000}
    $script:TestElapsed += [decimal]$Milliseconds / 1000
}
function Set-TestElapsedClock([string]$Source) {
    $tokens = $null; $errors = $null
    $ast = [Management.Automation.Language.Parser]::ParseInput($Source, [ref]$tokens, [ref]$errors)
    $changes = foreach ($node in $ast.FindAll({param($n) $true}, $true)) {
        $function = $node.Parent
        while ($null -ne $function -and $function -isnot [Management.Automation.Language.FunctionDefinitionAst]) {
            $function = $function.Parent
        }
        $replacement = $null
        if ($function.Name -eq 'Wait-Go') {
            if ($node -is [Management.Automation.Language.InvokeMemberExpressionAst] -and
                $node.Extent.Text -eq '[Diagnostics.Stopwatch]::StartNew()') {
                $replacement = '(New-TestClock)'
            }
            if ($node -is [Management.Automation.Language.StringConstantExpressionAst] -and
                $node.Value -eq 'Start-Sleep') { $replacement = 'Wait-TestAttempt' }
        }
        if ($function.Name -eq 'Get-AttemptRemaining' -and
            $node -is [Management.Automation.Language.MemberExpressionAst] -and
            $node.Extent.Text -eq '$Clock.Elapsed.TotalSeconds') {
            $replacement = '(Get-TestElapsed $Clock)'
        }
        if ($null -ne $replacement) { @{extent=$node.Extent; replacement=$replacement} }
    }
    foreach ($change in @($changes | Sort-Object {$_.extent.StartOffset} -Descending)) {
        $extent = $change.extent
        $Source = $Source.Remove($extent.StartOffset, $extent.EndOffset - $extent.StartOffset).Insert(
            $extent.StartOffset, $change.replacement)
    }
    $Source
}
""".replace("OPTIONS", json.dumps(options).replace("'", "''"))
    source = "$l[($b+1)..($e-1)] -join [Environment]::NewLine"
    assert command.count(source) == 1
    return bootstrap + command.replace(source, f"(Set-TestElapsedClock ({source}))")


@dataclass
class DelayedBody:
    value: object


def observable_client(folder, windows_binary=None):
    """A real executable: append one argument line per launch, remain visible for settling."""
    game = folder / "no-steam" / "Steam" / "steamapps" / "common" / "ProjectZomboid"
    game.mkdir(parents=True, exist_ok=True)
    client = game / "ProjectZomboid64.exe"
    args = folder / "launches.txt"
    if os.name == "nt":
        from doubles.fake_server import plan_windows_client

        shutil.copyfile(windows_binary, client)
        plan_windows_client(client, args, stay_ms=8000)
    else:
        client.write_text(f'#!/bin/sh\necho "$@" >> "{args}"\nsleep 8\n', encoding="utf-8")
        client.chmod(0o755)
    return args


def compile_observable_client(folder):
    from doubles.fake_server import CLIENT_SOURCE, CSC, compile_timeout_s

    source = folder / "observable.cs"
    target = folder / "observable.exe"
    source.write_text(CLIENT_SOURCE.replace("File.WriteAllText", "File.AppendAllText"))
    subprocess.run([str(Path(os.environ["WINDIR"]) / CSC), "/nologo",
                    f"/out:{target}", str(source)], capture_output=True, check=True,
                   timeout=compile_timeout_s())
    return target


def start_status(**changes):
    """Independent contract-2 wire fixture; never use the production projection."""
    return {
        "side": "B", "lobby_id": "a" * 32, "phase": "arrival",
        "explicit_ready": True, "implicit_ready": False, "connected": False,
        "go": "c" * 32, "deadline": 1000, "remaining_s": 90,
        "deadline_expired": False,
        "timeout_latched": False, "timeout_missing": [], "pending_decision": None,
        "degraded": False, "degraded_causes": [], "start_eligible": False,
        "go_poll_s": 0.25, "go_request_timeout_s": 2,
        "launch_authorized": True, **changes,
    }


def legacy_start_status(**changes):
    """Independent 18-key old-service reply, without silently upgrading its schema."""
    return {
        "side": "B", "lobby_id": "a" * 32, "phase": "arrival",
        "explicit_ready": True, "implicit_ready": False, "connected": False,
        "go": "c" * 32, "deadline": 1000, "remaining_s": 90,
        "timeout_latched": False, "timeout_missing": [], "pending_decision": None,
        "degraded": False, "degraded_causes": [], "start_eligible": False,
        "go_poll_s": 0.25, "go_request_timeout_s": 2,
        "launch_authorized": True, **changes,
    }


class StartService:
    """Loopback only. Replies can be JSON, raw bytes, (HTTP status, body), or callbacks.

    Only inert URL data is routed to this listener; the generated script, its hash check,
    installation, requests, schema validation, sleeps and game launch remain under test.
    Subprocess requests stay on loopback even outside Python socket monkeypatches.
    """

    def __init__(self, *, side="B", lobby_id="a" * 32, token="b" * 32):
        self.posts = []
        self.gets = []
        self.calls = []
        self.request_headers = []
        self.errors = []
        self.aborted = []
        self.body_missing = []
        self.workers = []
        self.default = start_status(side=side, lobby_id=lobby_id)
        self.ready = False
        self.stopping = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.respond(owner.posts)

            def do_GET(self):
                self.respond(owner.gets)

            def record_abort(self, phase, reason):
                owner.aborted.append({"method": self.command, "path": self.path,
                                      "phase": phase, "reason": str(reason)})

            def respond(self, queue):
                owner.workers.append(threading.current_thread())
                self.connection.settimeout(3)
                try:
                    received_at = time.monotonic()
                    expected = int(self.headers.get("Content-Length", "0"))
                    body = b""
                    missing_reason = None
                    while len(body) < expected:
                        try:
                            chunk = self.rfile.read1(expected - len(body))
                        except OSError as error:
                            missing_reason = f"{type(error).__name__}: {error}"
                            if isinstance(error, TimeoutError):
                                break
                            if not client_aborted(error):
                                raise
                            self.record_abort("request_body", error)
                            break
                        if not chunk:
                            missing_reason = "EOF before Content-Length bytes arrived"
                            self.record_abort("request_body", missing_reason)
                            break
                        body += chunk
                    owner.calls.append((self.command, self.path, body, received_at))
                    # Preserve duplicates as well as values, independently of call tuple users.
                    owner.request_headers.append(list(self.headers.raw_items()))
                    route = "ready" if self.command == "POST" else "start"
                    assert self.path == "/" + token + "/" + route
                    assert len(owner.calls) <= 32, "launcher exceeded the double request budget"
                    if self.command == "POST":
                        assert self.headers.get("Expect", "").lower() != "100-continue"
                        if len(body) != expected or expected == 0:
                            owner.body_missing.append({
                                "path": self.path, "expected": expected, "received": len(body),
                                "reason": missing_reason or "empty or absent Content-Length",
                            })
                            return  # Never grant readiness or consume a reply for a partial body.
                        assert json.loads(body) == {"side": side, "lobby_id": lobby_id}
                        assert self.headers.get_content_type() == "application/json"
                        owner.ready = True
                    reply = queue.pop(0) if queue else owner.default
                    if callable(reply):
                        reply = reply()
                    parts = reply if isinstance(reply, tuple) else (200, reply)
                    code, payload = parts[:2]
                    delayed = isinstance(payload, DelayedBody)
                    if delayed:
                        payload = payload.value
                    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                    phase = "response_headers"
                    try:
                        self.send_response(code)
                        self.send_header("Content-Length", str(len(raw)))
                        headers = {"Content-Type": "application/json"}
                        headers.update(parts[2] if len(parts) == 3 else {})
                        for key, value in headers.items():
                            self.send_header(key, value)
                        self.end_headers()
                        phase = "response_body"
                        if delayed:
                            owner.stopping.wait(8)
                        self.wfile.write(raw)
                    except OSError as error:
                        if not client_aborted(error):
                            raise
                        self.record_abort(phase, error)
                except Exception:
                    owner.errors.append(traceback.format_exc())

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.01}, daemon=True)

    @property
    def origin(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.stopping.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        assert not self.thread.is_alive()
        end = time.monotonic() + 5
        for worker in self.workers:
            worker.join(timeout=max(0, end - time.monotonic()))
            assert not worker.is_alive(), "loopback response handler did not finish"
        assert not self.errors, self.errors
        assert not self.body_missing, f"incomplete readiness request body: {self.body_missing}"

    def launcher(self, launcher):
        """Retain JOIN and all code; substitute only the test listener's origin in WAIT."""
        lines = launcher.split(b"\r\n")
        for i, line in enumerate(lines):
            if not line.startswith(b"::PZDUEL-WAIT "):
                continue
            if len(line.split(b" ")) != 2:
                continue  # Preserve corrupt marker fields for the script's own refusal.
            try:
                context = json.loads(base64.b64decode(line.split(b" ")[1], validate=True))
            except (ValueError, IndexError):
                continue  # Deliberately damaged fixture: let PowerShell refuse it.
            for key in ("ready_url", "status_url"):
                if key in context and isinstance(context[key], str):
                    context[key] = self.origin + urlsplit(context[key]).path
            lines[i] = b"::PZDUEL-WAIT " + base64.b64encode(json.dumps(context).encode())
        return b"\r\n".join(lines)


def run_embedded_check(
    launcher: bytes, typed: str, folder: Path, *, service=None, wall_offset_s=None,
    culture=None, timeout_s=RUN_TIMEOUT_S, interrupt_wait=False, elapsed_clock=None,
    unchanged=False,
) -> subprocess.CompletedProcess[bytes]:
    """Lance le `.bat` comme `cmd` le ferait après `set /p`, sur un poste sans le jeu."""
    pwsh = shutil.which("powershell.exe" if os.name == "nt" else "pwsh")
    if pwsh is None:
        pytest.skip("PowerShell absent : le flux embarqué n'a pas été exécuté")
    if os.name == "nt":
        from service.preflight import steam_from_registry

        assert not steam_from_registry(), "Real Steam present: refusing to risk a real game launch"
    # Existing installation tests also need a real go, never an external readiness request.
    if service is None:
        with StartService() as local:
            return run_embedded_check(launcher, typed, folder, service=local,
                                      wall_offset_s=wall_offset_s, culture=culture, timeout_s=timeout_s,
                                      interrupt_wait=interrupt_wait, elapsed_clock=elapsed_clock,
                                      unchanged=unchanged)
    if unchanged:
        # Compatibility evidence executes the already frozen bytes and command.
        # In particular, do not route/re-hash them with today's launcher helpers.
        assert wall_offset_s is culture is elapsed_clock is None and not interrupt_wait
    else:
        from service.guest_launcher import launcher_code

        routed = service.launcher(launcher)
        if "".join(typed.split()).lower() == launcher_code(launcher):
            code = launcher_code(routed)
            characters = iter(code.upper() if typed == typed.upper() else code)
            typed = "".join(char if char.isspace() else next(characters) for char in typed)
        launcher = routed
    bat = folder / "pz-duel-join.bat"
    bat.write_bytes(launcher)
    profile = folder / "profile"
    profile.mkdir(exist_ok=True)
    env = {
        **os.environ,
        "PZDUEL_SELF": str(bat),
        "PZDUEL_TYPED": typed,
        "USERPROFILE": str(profile),
        "ProgramFiles(x86)": str(folder / "no-steam"),
    }
    command = COMMAND.search(launcher).group(1).decode("ascii")
    if elapsed_clock is not None:
        command = control_elapsed_clock(command, elapsed_clock)
    if wall_offset_s is not None:
        command = offset_wall_clock(command, wall_offset_s)
    if culture is not None:
        assert culture in ("en-US", "fr-FR")
        command = f"[Threading.Thread]::CurrentThread.CurrentCulture='{culture}';" + command
    if interrupt_wait:
        # Stop the real launcher pipeline as Ctrl+C does: catch is skipped, finally runs.
        # A separate runspace lets this work with Windows PowerShell 5.1 and POSIX pwsh.
        # Observe entry into its sleep dependency, after the required immediate GET.
        # This avoids racing pipeline.Stop against that GET's HTTP body submission.
        command = r"""
function Start-Sleep([int]$Milliseconds) {
    Write-Host 'TEST-WAIT-ENTERED'
    Microsoft.PowerShell.Utility\Start-Sleep -Milliseconds $Milliseconds
}
""" + command
        script = command.replace("'", "''")
        command = """
$pipeline = [PowerShell]::Create()
try {
    [void]$pipeline.AddScript('SCRIPT')
    $pending = $pipeline.BeginInvoke()
    while (-not $pending.IsCompleted) {
        $waiting = @($pipeline.Streams.Information | Where-Object {
            $_.ToString().Contains('TEST-WAIT-ENTERED')
        })
        if ($waiting.Count -gt 0) {
            $pipeline.Stop()
            Write-Host 'TEST-PIPELINE-STOPPED'
            break
        }
        Start-Sleep -Milliseconds 10
    }
} finally {
    $pipeline.Dispose()
}
""".replace("SCRIPT", script)
    return subprocess.run(
        [pwsh, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        cwd=folder,
        env=env,
        timeout=timeout_s,
    )
