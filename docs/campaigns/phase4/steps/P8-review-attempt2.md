# P8 — constats de la revue sur la tentative 2 (30/11/2026)

Le BUILD de la deuxième tentative a été approuvé au build mais la revue a demandé des corrections ;
le FIX n'a jamais tourné (quota Codex épuisé). Ces quatre constats restent à traiter :

1. **major** — The launcher prints the service's fractional remaining_s as-is, so a real guest sees e.g. '89.7312 seconds remaining' (or '89,7312' on a French/German locale), not '90' then '89' as AC8 requires.

   Preuve : Wait-Go writes ('{0} seconds remaining (service)...' -f $status.remaining_s). The real engine publishes start.remaining_s = max(0.0, deadline - self._monotonic()) (service/engine.py:2669), which is a float with sub-second parts in production. PowerShell's -f operator formats a double using the current culture. Both P8 tests that check the display hide this. test_guest_launcher uses double replies with whole numbers (remaining_s=90/89). test_phase4's real-coordinator test advances a mocked monotonic clock by whole seconds, so the value is always 90.0 or 89.0. Fix: round on one side, e.g. [Math]::Ceiling($status.remaining_s) formatted with the invariant culture, or an integer remaining_s from the service. Then add a test with a fractional value such as 89.4.

2. **minor** — The number-adjacency check from Read-StrictJson was copied into Get-Libraries, the Steam libraryfolders.vdf parser. There it uses variables that do not exist in that function ($position, $Raw) and would throw the readiness-service error.

   Preuve : Get-Libraries only defines $text, $depth, $key and $found. The new lines check $position -lt $Raw.Length and $Raw.Substring($position, 1), then throw $BadStart. The guard is dead today because the VDF token regex only matches quoted strings and braces, so $token -match '^-?[0-9]' is never true. If that regex changes, or Set-StrictMode is enabled, Steam discovery would fail with the unrelated message 'The readiness service could not be reached...'. The lines should be removed from Get-Libraries.

3. **minor** — The ±300 s guest wall-clock test is vacuous: it only overrides Get-Date, which the generated script never calls.

   Preuve : run_embedded_check prepends 'function Get-Date { ([DateTime]::Now).AddSeconds(offset) }'. guest_launcher.py contains no Get-Date call. Other clock sources such as [DateTime]::Now or UtcNow are not affected. test_p8_pending_uses_service_remaining_then_launches_once[-300/300] therefore passes regardless of how the script uses the wall clock. AC8's clock-offset requirement is satisfied by inspection, not proven by this test.

4. **nit** — The poll interval and request timeout come from the file's embedded values; the go_poll_s and go_request_timeout_s published in each status response are checked but never used.

   Preuve : Start-Sleep uses $Context.go_poll_s and Read-StartResponse uses $Context.go_request_timeout_s. Assert-StartStatus only checks that $Status.go_poll_s and $Status.go_request_timeout_s are positive. Today the two agree because both come from one runtime config. The spec's 'poll current service status at go_poll_s' would read more naturally as the service-published value, or the status should be required to match the context.

