"""Le `.bat` autonome de l'invité : un fichier, sans archive, fonction pure de ses entrées.

D-G : le `.bat` porte chaque fichier du mod en base64, avec son chemin relatif et son SHA-256,
triés par nom. Ni zip ni `Expand-Archive` : les octets ne dépendent d'aucune version de zlib.
La logique est du PowerShell 5.1, relue dans le `.bat` par `$env:PZDUEL_SELF`, sans
`-EncodedCommand`.

D-H : mot de passe et adresse passent par une liste blanche, et tout le reste est refusé sans
citer la valeur. Rien n'est échappé : aucune valeur admise ne porte de caractère que `cmd` ou
PowerShell interpréterait. Elles voyagent en plus sur une ligne de données, hors du texte du
script : celui-ci est identique pour tous les duels, et le mot de passe ne figure pas dans ce
que la journalisation des blocs de script de Windows conserverait.

Disposition : `cmd` lit l'en-tête et s'arrête à `exit /b`. Tout ce qui suit n'est lu que par
PowerShell, entre des marqueurs qui occupent seuls leur ligne.

Code de vérification : le `.bat` voyage en `http://`, un intermédiaire peut donc le remplacer. Le
code est le début du SHA-256 de tout le fichier, lu à l'oral par l'hôte. Il ne peut pas figurer dans
le fichier, qui le ferait changer. Il est en hexadécimal pour que l'invité le compare AVANT d'ouvrir
le fichier, avec `certutil` : c'est le seul contrôle qui tienne contre un attaquant. Celui du `.bat`
s'exécute dans le fichier contrôlé, et un `.bat` substitué n'a qu'à l'omettre ; il n'arrête qu'un
fichier altéré qui garde ce contrôle, et le code n'est jamais affiché par le lanceur.

P9F18 : ce code est une option, éteinte par défaut (`check=False`). Le `.bat` direct ne demande
pas de code. Les deux variantes portent le contexte de l'invitation courante en données
inertes ; ni date de génération ni échéance de l'attente n'y figure.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import math
import os
import re
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

from .rules import GUEST_WAIT_MAX_S

CRLF = "\r\n"
# `cmd` coupe une ligne à 8191 caractères ; AC30 fixe le plafond du format.
MAX_LINE_BYTES = 8000
MAX_LAUNCHER_BYTES = 256 * 1024
BASE64_LINE_CHARS = 6000
MAX_PORT = 65535
# 64 bits : un faux fichier au même code coûte de l'ordre de 2^64 calculs, hors de portée d'un
# attaquant pendant la vie d'un lobby. Le PowerShell écrit la même valeur dans `$CodeChars`.
LAUNCHER_CODE_CHARS = 16
# Le client doit apparaître, puis tourner encore `CLIENT_SETTLE_S` secondes, dans les
# `CLIENT_START_S` secondes qui suivent son lancement ; sinon, le lancement a échoué. Le PowerShell
# écrit les mêmes valeurs dans `$StartSeconds` et `$SettleSeconds`.
CLIENT_START_S = 30
CLIENT_SETTLE_S = 5
# Le mod remplacé est gardé dans `Zomboid`, hors de `mods` : le jeu y verrait sinon deux mods de
# même identifiant.
PREVIOUS_SUFFIX = ".previous"

PASSWORD_ALLOWED = re.compile(r"[A-Za-z0-9._-]+")
HOST_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?")
MAX_HOST_CHARS = 253
MAX_LABEL_CHARS = 63
LOOPBACK_NAME = "localhost"

ADDRESS_REFUSED = "address refused: it must be an IPv4 address or a host name guests can reach"
PORT_REFUSED = "port refused: it must be a whole number from 1 to 65535"
PASSWORD_REFUSED = "password refused: only letters, digits, '.', '_' and '-' are allowed"
MOD_REFUSED = "mod refused: the folder holds no file"
MOD_UNREADABLE = "mod refused: its files could not be read"
FORMAT_REFUSED = "launcher refused: it would not fit the size limits of a .bat file"
INVITATION_REFUSED = "launcher refused: invalid invitation context"

SCRIPT_MARK = "::PZDUEL-SCRIPT"
DATA_MARK = "::PZDUEL-DATA"
JOIN_MARK = "::PZDUEL-JOIN"
WAIT_MARK = "::PZDUEL-WAIT"
MOD_MARK = "::PZDUEL-MOD"
FILE_MARK = "::PZDUEL-FILE"

# Le chemin complet : `cmd` essaierait sinon `powershell.exe` dans le dossier de téléchargement.
# Pas de `%` dans la commande, et rien que des apostrophes dedans : elle est entre guillemets.
# `-ExecutionPolicy Bypass` ne vaut que pour ce processus et ses enfants : rien n'est écrit dans le
# registre, aucun réglage ne survit, et une stratégie de groupe l'emporte. Il n'y a rien à resserrer.
# Il ne protège ni n'expose rien ici : la stratégie vise les fichiers de script, pas `-Command`.
# `PZDUEL_TYPED` est vidé d'abord (`set /p` garderait sinon une valeur héritée sur une ligne vide),
# et jamais développé par `cmd` : la saisie est libre, seul PowerShell la lit, comme une donnée.
_BATCH_HEAD = r"""@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "PZDUEL_SELF=%~f0"
"""
_BATCH_ASK = r"""echo pz-duel: this invitation is meant for a trusted network.
echo The code the host reads to you is the only protection against a replaced file.
echo It must be compared before this file is run: certutil -hashfile "this file" SHA256
echo must print a value that starts with that code. If it was not, close this window now.
echo This launcher asks for that code below. A launcher that does not ask for a code was replaced:
echo never run one, and ask the host for a new file.
set "PZDUEL_TYPED="
set /p "PZDUEL_TYPED=Type the code the host read to you, then press Enter: "
"""
_BATCH_RUN = rf""""%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop';$l=[IO.File]::ReadAllLines($env:PZDUEL_SELF,[Text.Encoding]::ASCII);$b=[Array]::IndexOf($l,'{SCRIPT_MARK}');$e=[Array]::IndexOf($l,'{DATA_MARK}');& ([ScriptBlock]::Create($l[($b+1)..($e-1)] -join [Environment]::NewLine)) $l"
set "PZDUEL_CODE=%ERRORLEVEL%"
if not "%PZDUEL_CODE%"=="0" echo pz-duel: the launcher failed. If no cause is shown above, PowerShell is probably blocked on this PC.
"""
_BATCH_EXIT = "exit /b %PZDUEL_CODE%"
# Avec le code : saisie et contrôle du fichier réellement servi.
BATCH = _BATCH_HEAD + _BATCH_ASK + _BATCH_RUN + 'if not "%PZDUEL_CODE%"=="0" pause\n' + _BATCH_EXIT
# Sans le code (P9F18, le défaut) : ni question, ni `pause`. Après un échec seulement, `timeout`
# laisse `FAILURE_READ_S` secondes pour lire la cause, puis la fenêtre se ferme d'elle-même.
FAILURE_READ_S = 30
BATCH_DIRECT = (
    _BATCH_HEAD
    + _BATCH_RUN
    + f'if not "%PZDUEL_CODE%"=="0" timeout /t {FAILURE_READ_S}\n'
    + _BATCH_EXIT
)

# PowerShell 5.1. `[IO.Path]::Combine` plutôt que `Join-Path`, qui lève sur un disque absent.
# Les chemins restent sans séparateur écrit en dur.
POWERSHELL = r"""param([string[]]$Lines)
$ErrorActionPreference = 'Stop'
$ClientName = 'ProjectZomboid64.exe'
$ModId = 'duelcore'
$Damaged = 'This launcher file is damaged. Ask the host for a new one.'
$BadStart = 'The readiness service could not be reached or returned an invalid response. Contact the host and reopen this file to retry for the current lobby.'
$GuestLimit = 'The independent guest wait limit was reached. Contact the host and reopen this file to retry for the current lobby.'
$NewInvitation = 'This invitation is no longer valid. Ask the host for the new file and optional code.'
$IncompatibleStart = 'This file needs a compatible contract-2 readiness service. Contact the host to update the service and obtain a new file and optional code.'
$CodeChars = 16
$StartSeconds = 30
$SettleSeconds = 5
$PollMs = 250
$ClientProcess = [IO.Path]::GetFileNameWithoutExtension($ClientName)
$NotStarted = 'Project Zomboid did not start, or closed at once. Start it once from Steam to check that it works, then run this file again.'
$CodeRefused = 'This is not the code of this file. Do not use it: ask the host for a new launcher.'

function Test-Code([string]$Path, [string]$Typed) {
    $sha = [Security.Cryptography.SHA256]::Create()
    $hash = [BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes($Path)))
    $code = $hash.Replace('-', '').Substring(0, $CodeChars).ToLowerInvariant()
    ($Typed -replace '\s', '').ToLowerInvariant() -ceq $code
}

function Get-Libraries([string]$Steam) {
    try {
        $file = [IO.Path]::Combine($Steam, 'steamapps', 'libraryfolders.vdf')
        if (-not [IO.File]::Exists($file)) { return }
        $text = [IO.File]::ReadAllText($file, [Text.Encoding]::UTF8)
    } catch {
        return
    }
    $depth = 0
    $key = $null
    $found = @()
    foreach ($match in [regex]::Matches($text, '(?s)"(?:[^"\\]|\\.)*"|[{}]|"')) {
        $token = $match.Value
        if ($token -eq '"') { return }
        if ($token -eq '{' -or $token -eq '}') {
            if ($token -eq '{') { $depth++ } else { $depth-- }
            $key = $null
            if ($depth -lt 0) { return }
        } elseif ($null -eq $key) {
            $key = $token.Substring(1, $token.Length - 2)
        } else {
            $value = [regex]::Replace($token.Substring(1, $token.Length - 2), '(?s)\\(.)', '$1')
            $current = $depth -eq 2 -and $key -ieq 'path'
            $legacy = $depth -eq 1 -and $key -match '^[0-9]+$'
            if ($value -and ($current -or $legacy)) { $found += $value }
            $key = $null
        }
    }
    if ($depth -eq 0) { $found }
}

function Get-SteamRoots {
    $default = ${env:ProgramFiles(x86)}
    if ($default) { [IO.Path]::Combine($default, 'Steam') }
    $keys = @(
        @('HKCU:\Software\Valve\Steam', 'SteamPath'),
        @('HKLM:\SOFTWARE\WOW6432Node\Valve\Steam', 'InstallPath')
    )
    foreach ($entry in $keys) {
        try {
            $value = (Get-ItemProperty -LiteralPath $entry[0] -Name $entry[1]).($entry[1])
            if ($value) { $value }
        } catch {
        }
    }
}

function Find-Client {
    $roots = @(Get-SteamRoots)
    $folders = $roots
    foreach ($root in $roots) { $folders += @(Get-Libraries $root) }
    foreach ($folder in $folders) {
        try {
            $client = [IO.Path]::Combine($folder, 'steamapps', 'common', 'ProjectZomboid', $ClientName)
            if ([IO.File]::Exists($client)) { return $client }
        } catch {
        }
    }
}

function Read-Client {
    Write-Host 'Project Zomboid was not found automatically.'
    $answer = $null
    try {
        $answer = Read-Host "Paste the folder that holds $ClientName, then press Enter"
    } catch {
    }
    if ($answer) { $answer = $answer.Trim().Trim('"') }
    if (-not $answer) { throw 'Project Zomboid was not found and no folder was given.' }
    $client = [IO.Path]::Combine($answer, $ClientName)
    if (-not [IO.File]::Exists($client)) { throw "$ClientName is not in the folder: $answer" }
    $client
}

function Read-Join([string[]]$Lines, [int]$Data) {
    $join = $Lines[$Data + 1].Split(' ')
    if ($join.Count -ne 4 -or $join[0] -cne '::PZDUEL-JOIN') { throw $Damaged }
    $wait = $Lines[$Data + 2].Split(' ')
    if ($wait.Count -ne 2 -or $wait[0] -cne '::PZDUEL-WAIT' -or -not $wait[1]) { throw $Damaged }
    $join
}

function Test-Number($Value) {
    ($Value -is [int] -or $Value -is [long] -or $Value -is [double] -or $Value -is [decimal]) -and
        -not [double]::IsNaN([double]$Value) -and -not [double]::IsInfinity([double]$Value)
}

# ConvertFrom-Json alone accepts ambiguous duplicate keys, and on some versions comments
# and trailing commas. Check JSON tokens first, including escaped duplicate property names.
function Read-StrictJson([string]$Raw) {
    if (-not $Raw.Trim().StartsWith('{') -or -not $Raw.Trim().EndsWith('}')) { throw $BadStart }
    $pattern = '"(?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*"|true|false|null|-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?|[{}\[\],:]'
    $tokens = [regex]::Matches($Raw, $pattern)
    $stack = New-Object Collections.Stack
    $position = 0
    $previous = ''
    for ($i = 0; $i -lt $tokens.Count; $i++) {
        $match = $tokens[$i]
        if ($Raw.Substring($position, $match.Index - $position) -match '[^\x20\t\r\n]') { throw $BadStart }
        $position = $match.Index + $match.Length
        $token = $match.Value
        # JSON numbers cannot be adjacent tokens (010 is accepted as octal by .NET).
        if ($token -match '^-?[0-9]' -and $position -lt $Raw.Length -and
            $Raw.Substring($position, 1) -cnotmatch '[\x20\t\r\n,}\]]') { throw $BadStart }
        if ($token -eq '{') {
            $stack.Push([Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase))
        } elseif ($token -eq '[') {
            $stack.Push($null)
        } elseif ($token -eq '}' -or $token -eq ']') {
            if ($previous -eq ',' -or $stack.Count -eq 0) { throw $BadStart }
            [void]$stack.Pop()
        } elseif ($token.StartsWith('"') -and $i + 1 -lt $tokens.Count -and $tokens[$i + 1].Value -eq ':') {
            if ($stack.Count -eq 0 -or $null -eq $stack.Peek()) { throw $BadStart }
            $key = (ConvertFrom-Json ('{"key":' + $token + '}')).key
            if (-not $stack.Peek().Add($key)) { throw $BadStart }
        }
        $previous = $token
    }
    if ($stack.Count -ne 0 -or $Raw.Substring($position) -match '[^\x20\t\r\n]') { throw $BadStart }
    $value = ConvertFrom-Json $Raw
    if ($null -eq $value -or $value -isnot [pscustomobject]) { throw $BadStart }
    $value
}

function Read-Context([string[]]$Lines, [int]$Data) {
    try {
        $encoded = $Lines[$Data + 2].Split(' ')[1]
        $context = Read-StrictJson ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($encoded)))
        $keys = @('side', 'lobby_id', 'token', 'ready_url', 'status_url', 'go_timeout_s', 'go_poll_s', 'go_request_timeout_s', 'guest_wait_s')
        if (@($context.PSObject.Properties).Count -ne $keys.Count) { throw $Damaged }
        foreach ($key in $keys) {
            if ($context.PSObject.Properties.Name -cnotcontains $key) { throw $Damaged }
        }
        if ($context.side -isnot [string] -or $context.side -cnotin @('A', 'B')) { throw $Damaged }
        foreach ($key in @('lobby_id', 'token')) {
            if ($context.$key -isnot [string] -or $context.$key -cnotmatch '^[0-9a-f]{32}$') { throw $Damaged }
        }
        foreach ($key in @('go_timeout_s', 'go_poll_s', 'go_request_timeout_s')) {
            if (-not (Test-Number $context.$key) -or $context.$key -le 0) { throw $Damaged }
        }
        if (-not (Test-Number $context.guest_wait_s) -or
            $context.guest_wait_s -le 0 -or $context.guest_wait_s -gt __GUEST_WAIT_MAX_S__) { throw $Damaged }
        $origin = $null
        foreach ($key in @('ready_url', 'status_url')) {
            if ($context.$key -isnot [string]) { throw $Damaged }
            $url = [uri]$context.$key
            $route = if ($key -eq 'ready_url') { 'ready' } else { 'start' }
            if (-not $url.IsAbsoluteUri -or $url.Scheme -cne 'http' -or $url.UserInfo -or
                $url.Query -or $url.Fragment -or $url.AbsolutePath -cne ('/' + $context.token + '/' + $route)) {
                throw $Damaged
            }
            if ($origin -and $url.Authority -cne $origin) { throw $Damaged }
            $origin = $url.Authority
        }
        $context
    } catch {
        throw $Damaged
    }
}

function Get-AttemptRemaining($Context, $Clock, [switch]$AllowExpired) {
    $remaining = [decimal]$Context.guest_wait_s - [decimal]$Clock.Elapsed.TotalSeconds
    if ($remaining -le 0 -and -not $AllowExpired) { throw $GuestLimit }
    $remaining
}

function Read-StartResponse($Context, [string]$Method, $Clock, [ref]$CompletedRemaining) {
    $handler = $null
    $http = $null
    $request = $null
    $response = $null
    $pending = $null
    $attemptLimited = $false
    $requestTimedOut = $false
    try {
        [void](Get-AttemptRemaining $Context $Clock)
        $handler = New-Object Net.Http.HttpClientHandler
        $handler.AllowAutoRedirect = $false
        $handler.UseProxy = $false
        $http = New-Object Net.Http.HttpClient($handler)
        $http.MaxResponseContentBufferSize = 65536
        $url = if ($Method -eq 'POST') { $Context.ready_url } else { $Context.status_url }
        $request = New-Object Net.Http.HttpRequestMessage([Net.Http.HttpMethod]::new($Method), $url)
        # .NET Framework otherwise waits for 100 Continue before sending the ready
        # body, consuming short request budgets before the service can read it.
        $request.Headers.ExpectContinue = $false
        $request.Headers.Add('X-PZDuel-Start-Contract', '2')
        if ($Method -eq 'POST') {
            $body = @{side = $Context.side; lobby_id = $Context.lobby_id} | ConvertTo-Json -Compress
            $request.Content = New-Object Net.Http.StringContent($body, [Text.Encoding]::UTF8, 'application/json')
        }
        # ResponseContentRead (the default) keeps the body within this same request timeout.
        $attemptRemaining = Get-AttemptRemaining $Context $Clock
        $attemptLimited = $attemptRemaining -le $Context.go_request_timeout_s
        $requestSeconds = [Math]::Min([double]$Context.go_request_timeout_s, $attemptRemaining)
        # FromSeconds rounds to whole milliseconds on .NET Framework. Keep fractional
        # budgets, round down to ticks, and recheck elapsed time after every completion.
        $ticks = [Math]::Floor($requestSeconds * [TimeSpan]::TicksPerSecond)
        if ($ticks -le 0) {
            if ($attemptLimited) { throw $GuestLimit }
            throw $BadStart
        }
        $http.Timeout = [TimeSpan]::FromTicks($ticks)
        $requestClock = [Diagnostics.Stopwatch]::StartNew()
        [void](Get-AttemptRemaining $Context $Clock)
        $pending = $http.SendAsync($request)
        $waitSeconds = [Math]::Min($requestSeconds - $requestClock.Elapsed.TotalSeconds,
            (Get-AttemptRemaining $Context $Clock))
        if ($waitSeconds -le 0 -or -not $pending.Wait([TimeSpan]::FromTicks(
            [Math]::Floor($waitSeconds * [TimeSpan]::TicksPerSecond)))) {
            $requestTimedOut = $true
            throw $BadStart
        }
        $response = $pending.GetAwaiter().GetResult()
        # Record completion before parsing/validation. An unavailable invitation
        # needs new-file guidance even when the response reaches the local limit.
        $CompletedRemaining.Value = Get-AttemptRemaining $Context $Clock -AllowExpired
        if ([int]$response.StatusCode -in @(403, 404, 410)) { throw $NewInvitation }
        if ([int]$response.StatusCode -ne 200 -or $response.Content.Headers.ContentType.MediaType -cne 'application/json') {
            throw $BadStart
        }
        $value = Read-StrictJson ($response.Content.ReadAsStringAsync().GetAwaiter().GetResult())
        # The caller validates identity/phase before enforcing the budget; a late
        # cancellation can never authorize launch or advise retrying a stale file.
        $value
    } catch {
        if ($_.Exception.Message -eq $NewInvitation) { throw $NewInvitation }
        # A request failure at the local deadline has the same recovery as local expiry.
        [void](Get-AttemptRemaining $Context $Clock)
        # Native timeout timers can signal within their millisecond granularity. If
        # this request consumed the attempt's remaining allowance, report that bound.
        if ($attemptLimited -and ($requestTimedOut -or ($null -ne $pending -and $pending.IsCanceled))) {
            throw $GuestLimit
        }
        if ($_.Exception.Message -eq $GuestLimit) { throw $GuestLimit }
        throw $BadStart
    } finally {
        if ($null -ne $response) { $response.Dispose() }
        if ($null -ne $request) { $request.Dispose() }
        if ($null -ne $http) { $http.Dispose() }
        if ($null -ne $handler) { $handler.Dispose() }
    }
}

function Assert-StartKeys($Value, [string[]]$Keys) {
    if ($Value -isnot [pscustomobject] -or @($Value.PSObject.Properties).Count -ne $Keys.Count) {
        throw $BadStart
    }
    foreach ($key in $Keys) {
        if ($Value.PSObject.Properties.Name -cnotcontains $key) { throw $BadStart }
    }
}

function Assert-StartSides($Sides) {
    if ($Sides -isnot [array]) { throw $BadStart }
    $previous = ''
    foreach ($side in $Sides) {
        if ($side -isnot [string] -or $side -cnotin @('A', 'B') -or
            [string]::CompareOrdinal($previous, $side) -ge 0) { throw $BadStart }
        $previous = $side
    }
}

function Assert-StartReason($Reason, [bool]$Pending) {
    if ($Reason -isnot [pscustomobject] -or $Reason.cause -isnot [string]) { throw $BadStart }
    if ($Reason.cause -ceq 'legacy_bypass') {
        Assert-StartKeys $Reason @('cause', 'side')
        if ($Reason.side -isnot [string] -or $Reason.side -cnotin @('A', 'B')) { throw $BadStart }
    } else {
        # Arrival continuations can occur in historical cause data, never in a
        # pending decision. Expiration itself is not a host approval request.
        Assert-StartKeys $Reason @('cause', 'phase', 'missing')
        if ($Pending -or $Reason.cause -cne 'timeout_continuation' -or
            $Reason.phase -isnot [string] -or $Reason.phase -cnotin @('readiness', 'arrival')) { throw $BadStart }
        Assert-StartSides $Reason.missing
    }
}

function Assert-StartStatus($Status, $Context) {
    if ($Status -isnot [pscustomobject]) { throw $BadStart }
    $keys = @('side', 'lobby_id', 'phase', 'explicit_ready', 'implicit_ready', 'connected', 'go',
        'deadline', 'remaining_s', 'deadline_expired', 'timeout_latched', 'timeout_missing', 'pending_decision',
        'degraded', 'degraded_causes', 'start_eligible', 'go_poll_s', 'go_request_timeout_s', 'launch_authorized')
    if ($Status.PSObject.Properties.Name -cnotcontains 'deadline_expired') {
        # Only the exact legacy key set warrants file/service upgrade guidance.
        Assert-StartKeys $Status @($keys | Where-Object { $_ -cne 'deadline_expired' })
        throw $IncompatibleStart
    }
    Assert-StartKeys $Status $keys
    foreach ($key in @('side', 'lobby_id', 'phase')) {
        if ($Status.$key -isnot [string]) { throw $BadStart }
    }
    if ($Status.side -cnotin @('A', 'B') -or $Status.lobby_id -cnotmatch '\A[0-9a-f]{32}\z' -or
        $Status.phase -cnotin @('idle', 'readiness', 'arrival', 'complete', 'terminated')) { throw $BadStart }
    if ($Status.side -cne $Context.side -or $Status.lobby_id -cne $Context.lobby_id) { throw $NewInvitation }
    foreach ($key in @('explicit_ready', 'implicit_ready', 'connected', 'deadline_expired', 'timeout_latched',
                       'degraded', 'start_eligible', 'launch_authorized')) {
        if ($Status.$key -isnot [bool]) { throw $BadStart }
    }
    foreach ($key in @('go_poll_s', 'go_request_timeout_s')) {
        if (-not (Test-Number $Status.$key) -or $Status.$key -le 0) { throw $BadStart }
    }
    if ($Status.timeout_latched -or $Status.degraded_causes -isnot [array]) { throw $BadStart }
    Assert-StartSides $Status.timeout_missing
    $active = $Status.phase -cin @('readiness', 'arrival')
    if ($active) {
        # The service UTC deadline is informative data, never guest clock arithmetic.
        foreach ($key in @('deadline', 'remaining_s')) {
            if (-not (Test-Number $Status.$key) -or $Status.$key -lt 0) { throw $BadStart }
        }
        # Projection reads the clock after reconciliation and can reach zero first.
        if ($Status.deadline_expired -and $Status.remaining_s -ne 0) { throw $BadStart }
    } elseif ($null -ne $Status.deadline -or $null -ne $Status.remaining_s -or $Status.deadline_expired) {
        throw $BadStart
    }
    # Missing sides describe the first timeout, not the current readiness/presence.
    if (-not $Status.deadline_expired -and $Status.timeout_missing.Count -gt 0) { throw $BadStart }
    foreach ($reason in $Status.degraded_causes) { Assert-StartReason $reason $false }
    if ($Status.degraded -ne ($Status.degraded_causes.Count -gt 0)) { throw $BadStart }
    $ownBypass = $false
    $pendingRecorded = $false
    foreach ($reason in $Status.degraded_causes) {
        if ($reason.cause -ceq 'legacy_bypass') {
            if ($reason.side -ceq $Status.side) { $ownBypass = $true }
            if ($null -ne $Status.pending_decision -and $reason.side -ceq $Status.pending_decision.side) {
                $pendingRecorded = $true
            }
        }
    }
    if ($Status.implicit_ready -and (-not $Status.connected -or -not $ownBypass)) { throw $BadStart }
    if ($null -ne $Status.pending_decision) {
        Assert-StartReason $Status.pending_decision $true
        if ($Status.phase -cne 'readiness' -or -not $pendingRecorded -or
            ($Status.pending_decision.side -ceq $Status.side -and $Status.implicit_ready)) { throw $BadStart }
    }
    if ($null -ne $Status.go -and ($Status.go -isnot [string] -or
        $Status.go -cnotmatch '\A[0-9a-f]{32}\z')) { throw $BadStart }
    # A side response cannot reveal whether the other side is connected or ready.
    # Enforce the implications visible here, without reconstructing public side maps.
    if ($Status.start_eligible -and (-not $Status.connected -or
        $Status.phase -cnotin @('arrival', 'complete') -or $null -ne $Status.pending_decision)) { throw $BadStart }
    if ($Status.launch_authorized) {
        if ($Status.phase -cne 'arrival' -or $null -eq $Status.go -or
            $null -ne $Status.pending_decision) { throw $BadStart }
    } elseif ($null -ne $Status.go) { throw $BadStart }
    if ($Status.connected -and $Status.phase -cin @('arrival', 'complete')) {
        throw 'You are already connected. Disconnect before reopening the file from the host.'
    }
    if ($Status.phase -ceq 'arrival' -and -not $Status.launch_authorized) { throw $BadStart }
    if ($Status.phase -ceq 'terminated') { throw $NewInvitation }
    # This gate follows our successful readiness POST; inactive phases cannot start a client.
    if (-not $active -or -not $Status.explicit_ready) { throw $BadStart }
}

function Wait-Go($Context) {
    Add-Type -AssemblyName System.Net.Http
    # Local preparation and optional verification have finished. This one clock also
    # travels to the final native launch check; neither service timing nor UTC owns it.
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $completedRemaining = 0
    $status = Read-StartResponse $Context 'POST' $clock ([ref]$completedRemaining)
    Assert-StartStatus $status $Context
    [void](Get-AttemptRemaining $Context $clock)
    Write-Host 'Waiting for the host...'
    # Always confirm current authority with an immediate GET, even if POST returned go.
    while ($true) {
        [void](Get-AttemptRemaining $Context $clock)
        $status = Read-StartResponse $Context 'GET' $clock ([ref]$completedRemaining)
        Assert-StartStatus $status $Context
        $remaining = Get-AttemptRemaining $Context $clock
        if ($status.launch_authorized) { return $clock }
        # Validation consumes part of the interval measured from response completion.
        # Keep at least the sleep API's 1 ms resolution before decimal conversion:
        # tiny positive intervals must not round to zero and cause a busy poll loop.
        # Service suggestions and informative expiry do not change the saved timing.
        $nextRemaining = $completedRemaining - [decimal]([Math]::Min(
            [Math]::Max(0.001, [double]$Context.go_poll_s), [double]$Context.guest_wait_s))
        do {
            $remaining = Get-AttemptRemaining $Context $clock
            $sleepSeconds = [Math]::Min($remaining, $remaining - $nextRemaining)
            if ($sleepSeconds -le 0) { break }
            $sleepMs = [Math]::Min([double][int]::MaxValue, [Math]::Ceiling($sleepSeconds * 1000))
            Start-Sleep -Milliseconds $sleepMs
            $remaining = Get-AttemptRemaining $Context $clock
        } while ($remaining -gt $nextRemaining)
    }
}

function Write-Mod([string[]]$Lines, [int]$Data, [string]$Root) {
    $entries = New-Object Collections.ArrayList
    $entry = $null
    for ($i = $Data + 4; $i -lt $Lines.Count; $i++) {
        $line = $Lines[$i]
        if ($line.StartsWith('::PZDUEL-FILE ')) {
            $fields = $line.Split(' ')
            $entry = @{ Sum = $fields[1]; Name = $fields[2]; Data = New-Object Text.StringBuilder }
            [void]$entries.Add($entry)
        } elseif ($null -ne $entry) {
            [void]$entry.Data.Append($line)
        }
    }
    $header = $Lines[$Data + 3].Split(' ')
    if ($header.Count -ne 2 -or $header[0] -cne '::PZDUEL-MOD' -or $header[1] -cne [string]$entries.Count) {
        throw $Damaged
    }
    $sha = [Security.Cryptography.SHA256]::Create()
    foreach ($entry in $entries) {
        try {
            $name = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($entry.Name))
            $bytes = [Convert]::FromBase64String($entry.Data.ToString())
        } catch {
            throw $Damaged
        }
        $file = [IO.Path]::Combine($Root, $name)
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($file))
        [IO.File]::WriteAllBytes($file, $bytes)
        $hash = $sha.ComputeHash([IO.File]::ReadAllBytes($file))
        $sum = [BitConverter]::ToString($hash).Replace('-', '').ToLowerInvariant()
        if ($sum -cne $entry.Sum) { throw $Damaged }
    }
}

function Start-Client([string]$Client, [string[]]$Join, $Context, $Clock) {
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $Client
    $info.Arguments = '-nosteam +connect ' + $Join[1] + ':' + $Join[2] + ' +password ' + $Join[3]
    $info.WorkingDirectory = [IO.Path]::GetDirectoryName($Client)
    $info.UseShellExecute = $true
    [void](Get-AttemptRemaining $Context $Clock)
    [void][Diagnostics.Process]::Start($info)
}

# The game's processes, by name: the one started may hand over to another, so its object proves nothing.
function Get-ClientIds {
    @(Get-Process | Where-Object {
        [IO.Path]::GetFileNameWithoutExtension($_.ProcessName) -ieq $ClientProcess
    } | ForEach-Object { $_.Id })
}

# True once a game process that was not there before has run for $SettleSeconds.
# One that appears then vanishes is a failure at once; none at all is one after $StartSeconds.
function Wait-Client([int[]]$Before) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $seen = $null
    while ($clock.Elapsed.TotalSeconds -lt $StartSeconds) {
        $new = @(Get-ClientIds | Where-Object { $Before -notcontains $_ })
        if ($new.Count -gt 0) {
            if ($null -eq $seen) { $seen = $clock.Elapsed.TotalSeconds }
            if ($clock.Elapsed.TotalSeconds - $seen -ge $SettleSeconds) { return $true }
        } elseif ($null -ne $seen) {
            return $false
        }
        Start-Sleep -Milliseconds $PollMs
    }
    $false
}

function Get-Sums([string]$Folder) {
    $sha = [Security.Cryptography.SHA256]::Create()
    $root = [IO.Path]::GetFullPath($Folder)
    $sums = foreach ($file in [IO.Directory]::GetFiles($root, '*', [IO.SearchOption]::AllDirectories)) {
        $hash = [BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes($file)))
        $file.Substring($root.Length) + ' ' + $hash
    }
    (@($sums) | Sort-Object) -join "`n"
}

# The replaced mod goes to Zomboid, outside mods. One that equals the new mod is not kept:
# it would push out the guest's own earlier mod, on a rematch.
function Save-Previous([string]$Previous, [string]$Target, [string]$Backup) {
    if ((Get-Sums $Previous) -ceq (Get-Sums $Target)) {
        Remove-Item -LiteralPath $Previous -Recurse -Force
        if (Test-Path -LiteralPath $Backup) {
            Write-Host "Your earlier $ModId mod is still kept in: $Backup"
        }
        return
    }
    if (Test-Path -LiteralPath $Backup) { Remove-Item -LiteralPath $Backup -Recurse -Force }
    Move-Item -LiteralPath $Previous -Destination $Backup
    Write-Host "Your previous $ModId mod was not deleted. It is kept in: $Backup"
    Write-Host "To go back to it, quit the game, delete $Target and move that folder back in its place, named $ModId."
}

if (-not (Test-Code $env:PZDUEL_SELF $env:PZDUEL_TYPED)) {
    Write-Host ('ERROR: ' + $CodeRefused) -ForegroundColor Red
    Write-Host 'The game was not started and the installed mod was not changed.'
    exit 1
}

$stage = $null
$keepStage = $false
$code = 1
try {
    $data = [Array]::IndexOf($Lines, '::PZDUEL-DATA')
    $join = Read-Join $Lines $data
    $context = Read-Context $Lines $data
    $client = Find-Client
    if (-not $client) { $client = Read-Client }
    if (-not $env:USERPROFILE) { throw 'USERPROFILE is not set.' }
    $zomboid = [IO.Path]::Combine($env:USERPROFILE, 'Zomboid')
    $mods = [IO.Path]::Combine($zomboid, 'mods')
    $target = [IO.Path]::Combine($mods, $ModId)
    $backup = [IO.Path]::Combine($zomboid, $ModId + '.previous')
    if (Test-Path -LiteralPath $zomboid) {
        foreach ($folder in [IO.Directory]::GetDirectories($zomboid, ('.' + $ModId + '-*'))) {
            $saved = [IO.Path]::Combine($folder, 'previous')
            if ([IO.Directory]::Exists($saved)) { Write-Host "Previous mod saved in: $saved" }
        }
    }
    $stage = [IO.Path]::Combine($zomboid, '.' + $ModId + '-' + [Guid]::NewGuid().ToString('N'))
    $staged = [IO.Path]::Combine($stage, 'new')
    $previous = [IO.Path]::Combine($stage, 'previous')
    $rejected = [IO.Path]::Combine($stage, 'rejected')
    Write-Host 'Checking the duel mod...'
    Write-Mod $Lines $data $staged
    [void][IO.Directory]::CreateDirectory($mods)
    # Ctrl+C skips catch blocks. Keep the installed mod in place throughout the
    # service wait, so finally can safely remove the disposable staged files.
    $attempt = Wait-Go $context
    $replacing = Test-Path -LiteralPath $target
    if ($replacing) {
        # Ctrl+C can bypass catch. Protect the original before the first move.
        $keepStage = $true
        Move-Item -LiteralPath $target -Destination $previous
    }
    $waited = $false
    try {
        Move-Item -LiteralPath $staged -Destination $target
        Write-Host 'Starting Project Zomboid...'
        $before = Get-ClientIds
        Start-Client $client $join $context $attempt
        Write-Host "Checking that the game keeps running ($SettleSeconds seconds)..."
        $waited = $true
        if (-not (Wait-Client $before)) { throw $NotStarted }
    } catch {
        $cause = $_.Exception.Message
        try {
            if (Test-Path -LiteralPath $target) { Move-Item -LiteralPath $target -Destination $rejected }
            if ($replacing) { Move-Item -LiteralPath $previous -Destination $target }
            $keepStage = $false
        } catch {
            $keepStage = $true
            throw "$cause The previous mod could not be put back; it is kept in: $previous"
        }
        if ($waited) {
            $keepStage = $true
            throw "$cause The installed mod was not changed. The mod that was tried is kept in: $rejected"
        }
        throw $cause
    }
    $code = 0
    Write-Host 'Project Zomboid is running.'
    if ($replacing) {
        try {
            Save-Previous $previous $target $backup
            $keepStage = $false
        } catch {
            $keepStage = $true
            Write-Host "Your previous $ModId mod is kept in: $previous"
        }
    }
} catch {
    Write-Host ('ERROR: ' + $_.Exception.Message) -ForegroundColor Red
    if (-not $keepStage) { Write-Host 'The game was not started and the installed mod was not changed.' }
    Write-Host 'If Project Zomboid is running, close it before retrying.'
} finally {
    if ($stage -and -not $keepStage -and (Test-Path -LiteralPath $stage)) {
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    }
}
exit $code""".replace("__GUEST_WAIT_MAX_S__", str(GUEST_WAIT_MAX_S))


# Ce que le code ajoute au script, et rien d'autre : le lanceur direct est le même script sans ces
# quatre morceaux (P9F18). Chacun doit s'y trouver une fois, sinon l'import échoue.
_CODE_PARTS = (
    "$CodeChars = 16\n",
    "$CodeRefused = 'This is not the code of this file. Do not use it: ask the host for a new launcher.'\n",
    r"""function Test-Code([string]$Path, [string]$Typed) {
    $sha = [Security.Cryptography.SHA256]::Create()
    $hash = [BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes($Path)))
    $code = $hash.Replace('-', '').Substring(0, $CodeChars).ToLowerInvariant()
    ($Typed -replace '\s', '').ToLowerInvariant() -ceq $code
}

""",
    r"""if (-not (Test-Code $env:PZDUEL_SELF $env:PZDUEL_TYPED)) {
    Write-Host ('ERROR: ' + $CodeRefused) -ForegroundColor Red
    Write-Host 'The game was not started and the installed mod was not changed.'
    exit 1
}

""",
)


def _without_code(script: str) -> str:
    for part in _CODE_PARTS:
        if script.count(part) != 1:
            raise AssertionError(f"launcher script: code part not found once: {part[:30]!r}")
        script = script.replace(part, "")
    return script


POWERSHELL_DIRECT = _without_code(POWERSHELL)


class LauncherRefused(ValueError):
    """Valeur que le `.bat` ne peut pas porter. Le message ne la cite jamais : secret possible."""


def _is_usable_ipv4(text: str) -> bool:
    try:
        address = ipaddress.IPv4Address(text)
    except ValueError:
        return False
    return not (address.is_loopback or address.is_link_local or address.is_unspecified)


def is_usable_address(address: object) -> bool:
    """H7 : une IPv4 ou un nom d'hôte, sans la boucle, l'adresse nulle ni le lien local.

    Un dernier label qui commence par un chiffre n'est pas un nom : `127.1`, `2130706433` ou
    `0x7f.1` désignent la boucle pour le résolveur, et seule une IPv4 complète est admise.
    """
    if not isinstance(address, str):
        return False
    name = address.removesuffix(".")
    labels = name.split(".")
    if len(name) > MAX_HOST_CHARS:
        return False
    if not all(len(item) <= MAX_LABEL_CHARS and HOST_LABEL.fullmatch(item) for item in labels):
        return False
    if labels[-1][0].isdigit():
        return _is_usable_ipv4(address)
    return labels[-1].lower() != LOOPBACK_NAME


def _is_port(port: object) -> bool:
    return isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= MAX_PORT


def read_mod(mod_src: str | os.PathLike[str]) -> tuple[str, ...]:
    """Lit et hache le mod : la seule étape lente du `.bat`, à faire hors de tout verrou.

    Rend les lignes de données que `build_launcher` accepte à la place du dossier, ou lève
    `LauncherRefused`.
    """
    return tuple(_mod_lines(mod_src))


def _mod_lines(mod_src: str | os.PathLike[str]) -> list[str]:
    """Rend le mod en lignes de données, avec les fichiers et l'ordre de `mod_fingerprint`."""
    root = Path(mod_src)
    files = {path.relative_to(root).as_posix(): path for path in root.rglob("*") if path.is_file()}
    if not files:
        raise LauncherRefused(MOD_REFUSED)
    lines = [f"{MOD_MARK} {len(files)}"]
    for name in sorted(files):
        try:
            content = files[name].read_bytes()
        except OSError as failure:
            raise LauncherRefused(MOD_UNREADABLE) from failure
        encoded_name = base64.b64encode(name.encode("utf-8")).decode("ascii")
        lines.append(f"{FILE_MARK} {hashlib.sha256(content).hexdigest()} {encoded_name}")
        encoded = base64.b64encode(content).decode("ascii")
        lines += [
            encoded[start : start + BASE64_LINE_CHARS]
            for start in range(0, len(encoded), BASE64_LINE_CHARS)
        ]
    return lines


def launcher_code(launcher: bytes) -> str:
    """Rend le code que l'hôte lit à l'invité : le début du SHA-256 des octets servis."""
    return hashlib.sha256(launcher).hexdigest()[:LAUNCHER_CODE_CHARS]


def build_launcher(
    address: str,
    port: int,
    password: str,
    mod: str | os.PathLike[str] | tuple[str, ...] | LauncherRefused,
    *,
    invitation: Mapping[str, object],
    check: bool = False,
) -> bytes:
    """Rend les octets du `.bat`, ou lève `LauncherRefused`. Rien n'est écrit (R6).

    `mod` est le dossier du mod, ou ce que `read_mod` en a rendu, refus compris : sous cette
    forme, rien n'est lu ni haché ici et l'appelant peut tenir un verrou. Un refus du mod ne
    passe qu'après ceux de l'adresse, du port et du mot de passe.

    Les mêmes entrées rendent les mêmes octets : ni date, ni tirage, ni chemin de l'hôte.

    `check` (P9F18) : faux, le défaut, rend le lanceur direct, qui ne demande rien ; vrai, celui
    qui exige le code de `launcher_code`. La ligne `JOIN_MARK` est la même dans les deux.

    `invitation` est obligatoire : side, lobby_id, token, ready_url, status_url et les trois
    durées go_*_s, plus le budget invité guest_wait_s (0 < budget <= GUEST_WAIT_MAX_S).
    Les routes doivent désigner la même autorité HTTP et le même jeton, sur
    l'hôte de JOIN. Les données sont validées puis sérialisées dans un ordre fixe, sans
    interpolation PowerShell.
    """
    _check_join(address, port, password)
    wait_line = _invitation_line(invitation, address)
    if isinstance(mod, LauncherRefused):
        raise mod
    lines = [
        *(BATCH if check else BATCH_DIRECT).splitlines(),
        SCRIPT_MARK,
        *(POWERSHELL if check else POWERSHELL_DIRECT).splitlines(),
        DATA_MARK,
        f"{JOIN_MARK} {address} {port} {password}",
        wait_line,
        *(mod if isinstance(mod, tuple) else read_mod(mod)),
    ]
    launcher = (CRLF.join(lines) + CRLF).encode("ascii")
    if max(map(len, lines)) > MAX_LINE_BYTES or len(launcher) >= MAX_LAUNCHER_BYTES:
        raise LauncherRefused(FORMAT_REFUSED)
    return launcher


def _invitation_line(invitation: Mapping[str, object], address: str) -> str:
    timing_keys = ("go_timeout_s", "go_poll_s", "go_request_timeout_s")
    keys = {"side", "lobby_id", "token", "ready_url", "status_url", *timing_keys, "guest_wait_s"}
    if not isinstance(invitation, Mapping) or set(invitation) != keys:
        raise LauncherRefused(INVITATION_REFUSED)
    context = dict(invitation)
    if context["side"] not in ("A", "B"):
        raise LauncherRefused(INVITATION_REFUSED)
    for key in ("lobby_id", "token"):
        value = context[key]
        if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{32}", value) is None:
            raise LauncherRefused(INVITATION_REFUSED)
    origin = None
    for key, route in (("ready_url", "ready"), ("status_url", "start")):
        value = context[key]
        if not isinstance(value, str):
            raise LauncherRefused(INVITATION_REFUSED)
        try:
            url = urlsplit(value)
            host, port = url.hostname, url.port
            current_origin = f"http://{host}:{port}"
            expected = f"http://{url.netloc}/{context['token']}/{route}"
            valid = (is_usable_address(host)
                     and host.removesuffix(".") == address.removesuffix(".").lower()
                     and _is_port(port) and url.netloc.lower() == f"{host}:{port}"
                     and value == expected)
        except ValueError:
            raise LauncherRefused(INVITATION_REFUSED) from None
        if not valid or (origin is not None and current_origin != origin):
            raise LauncherRefused(INVITATION_REFUSED)
        origin = current_origin
    for key in (*timing_keys, "guest_wait_s"):
        value = context[key]
        if type(value) not in (int, float):
            raise LauncherRefused(INVITATION_REFUSED)
        try:
            valid = (math.isfinite(value) and value > 0
                     and (key != "guest_wait_s" or value <= GUEST_WAIT_MAX_S))
        except OverflowError:
            valid = False
        if not valid:
            raise LauncherRefused(INVITATION_REFUSED)
        context[key] = float(value)
    payload = json.dumps(context, sort_keys=True, separators=(",", ":"), allow_nan=False)
    encoded = base64.b64encode(payload.encode("ascii")).decode("ascii")
    return f"{WAIT_MARK} {encoded}"


def _check_join(address: object, port: object, password: object) -> None:
    if not is_usable_address(address):
        raise LauncherRefused(ADDRESS_REFUSED)
    if not _is_port(port):
        raise LauncherRefused(PORT_REFUSED)
    if not isinstance(password, str) or not PASSWORD_ALLOWED.fullmatch(password):
        raise LauncherRefused(PASSWORD_REFUSED)
