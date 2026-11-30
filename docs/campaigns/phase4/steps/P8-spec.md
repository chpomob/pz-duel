---
name: phase4-p8
step: P8
based-on: docs/campaigns/phase4/plan.md
spec: docs/campaigns/phase4/spec.md
---

# P8 — Execute the PowerShell readiness/wait gate in both modes

## Problème

Place readiness submission after successful local validation/preparation and before the game's `+connect` invocation. In checked mode verify the actual file before installation, readiness or launch. Poll current service status at `go_poll_s`, bound each HTTP operation by `go_request_timeout_s`, and print service-reported remaining seconds without computing an independent deadline. Accept launch only from a well-formed current-side/current-lobby authorized go response. A latched timeout exits without launch with host-contact/reopen guidance; invalidated phase-4 authority requests a new file and optional code. Connection refusal, malformed JSON/schema, wrong invitation and timeout errors give readable retry/reopen or host-contact instructions and never launch. Reopening the current file registers readiness idempotently and can obtain an already-issued go after continuation. Keep this identical in both verification modes. Extend the existing real PowerShell harness to use a loopback server and observable fake game executable, leaving the script's own waiting/validation code under test.

## Exigences de la spec couvertes

- **R3** — Every newly generated launcher, with or without the optional verification code, must carry the current invitation's readiness/go context and configured durations, register readiness after local launch prerequisites succeed, visibly show the service-reported remaining wait, and obtain a valid go for that invitation before executing its game connection launch. It must use current status from the service rather than starting a new readiness budget when opened; the guest's wall clock must not alter expiry. A pending, malformed, expired or failed response is never permission to connect. On a reported latched timeout the launcher must end the waiting attempt with no launch and tell the guest to contact the host, then reopen the same current-lobby file after the host continues. Reopening may register readiness idempotently and fetch current status, including an already issued valid go. A phase-4 file from an ended lobby must refuse to launch and instruct the guest to obtain the new file and optional code from the host. A network failure must give an actionable explanation and retry/reopen or host-contact guidance; it must not silently launch the game. Preserve the optional SHA-256 code check against the actual served file, refusal on an incorrect code before installation/readiness/launch, input validation, mod integrity and installation behavior, deterministic generation for identical inputs independent of generation time, and the existing launcher size limits.
- **R4** — Bound readiness and post-go arrival waiting with top-level `go_timeout_s` in `service/runtime.json`; top-level `go_poll_s` controls start-status polling and top-level `go_request_timeout_s` controls individual readiness/status request deadlines. Ship defaults of 120 seconds, 1 second and 5 seconds respectively, require finite positive values, and preserve the unrelated `upnp.request_timeout_s` setting. At expiration, latch timeout, identify missing readiness or connections, and require the host to cancel or explicitly continue in announced degraded mode. Late valid readiness is recorded as explicit readiness without clearing the latch or issuing go. A readiness-timeout continuation clears that latch and issues the single go even with missing readiness; it records timeout continuation as a degraded cause even if late explicit readiness is now complete. After go, continuation clears the arrival-timeout latch and starts a fresh `go_timeout_s` arrival interval from the decision, restores retrieval of the same go, and never issues another go or repeats a service-managed client launch. Each further arrival expiration latches again, requires another host decision and prevents countdown until resolved. Neither a timeout nor a network error may automatically authorize a launch. A legacy/manual connection before its side completed the supported readiness/go flow is accepted without a kick or refusal based solely on bypassing that flow, immediately marks the start degraded with its side/cause, and, if go has not yet been issued, blocks go pending an explicit host cancel/continue decision available immediately. Before that approval, even two explicit readiness signals cannot issue go. A bypass first observed after go records its cause without recalling the issued go, creating another go or resetting the arrival interval. Bypass continuation allows a currently connected bypassing side to count as implicitly ready without changing its explicit-readiness flag; once each side is explicitly ready or is currently connected with approved bypass, issue the single go unless a timeout is latched. An approval before go does not reset the original readiness deadline. All continuations retain the two-connected-player countdown prerequisite; degraded causes persist through the match.
- **R7** — Add regression coverage for the new start and replace only assertions that intentionally contradict R1–R6, retaining equivalent unrelated protection for security, replay, contract/probe checks, announcements and platform launch behavior. The service must remain standard-library-only. The default test run must reject accidental non-loopback network access, including readiness/go attempts, while permitting loopback doubles; real-game integration remains explicit opt-in. Deliver a passing full default suite on Python 3.12, 3.13 and 3.14 on Linux and Windows, and preserve the existing build and release workflow checks without broadening their scope.

## Critères d'acceptation de cette étape

Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :

AC7–AC8 and AC10: execute generated flow on Windows for both modes, pending then go with exactly one intended address/port/password launch, malformed or failed responses with zero launches, wrong optional code with zero installation/readiness/launch, local preparation failure leaving readiness false, wall-clock offsets ±300 seconds with displayed 90 then 89, timeout exit/reopen before continuation/reopen after continuation, and stale saved file on rematch refusing launch. Retain existing installation and hostile-input tests. Missing PowerShell locally is reported as unexecuted; mandatory Windows matrix coverage cannot be replaced by source-string assertions or a mocked wait function.

Critères de la spec cités, texte intégral :

- **AC7** (R3) — Execute the generated PowerShell flow under Windows against a loopback readiness/go double and an observable fake game client. Pending responses produce 0 client launches; a valid go produces exactly 1 launch with the intended address, port and password. Invalid JSON/status, wrong invitation, expired invitation, connection refusal and request timeout each produce 0 launches and a readable recovery instruction. An incorrect optional code produces 0 installation, readiness and launch operations. Existing tampering, hostile-input and installation regressions retain their protections.
- **AC8** (R3) — Open a launcher 30 seconds into the default 120-second readiness interval: status reports 90 seconds remaining and the launcher displays 90, then 89 after the service advances 1 second, including with the guest wall clock offset by +300 or -300 seconds. At the service's latched expiration the waiting attempt ends with 0 launches and an instruction to contact the host and reopen this file after continuation. Reopen before continuation: valid readiness is retained but the latch remains, with 0 launches; reopen after continuation during an active arrival interval: obtain the current go and launch exactly 1 client in that successful attempt. Local preparation failure before readiness registration leaves that side unready and reports the local failure.
- **AC10** (R4) — Override top-level `go_timeout_s`, `go_poll_s` and `go_request_timeout_s` to 12 seconds, 0.25 seconds and 2 seconds respectively; readiness/arrival intervals including renewed intervals, status poll cadence and readiness/status request bounds in host and guest paths follow those values, while `upnp.request_timeout_s` retains its separate 3-second default. Zero, negative and non-finite values for each go setting are rejected with a configuration error identifying the key. Submit the missing side's valid readiness after a latched readiness timeout: its explicit flag becomes true exactly once, timeout stays latched and 0 go decisions occur. Host continuation then emits exactly 1 go, records a timeout-continuation degraded cause, and retains both explicit readiness flags; the guest recovery instructions match AC8.

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    service/guest_launcher.py, tests/test_guest_launcher.py, tests/doubles/launcher_check.py, tests/test_phase4.py

- Ne modifier aucun autre fichier de production. Si un fichier hors liste doit changer, tu t'arrêtes et tu
  l'écris dans le rapport plutôt que de l'éditer.
- Ne supprimer ni affaiblir un test existant. Seuls les tests nommés dans la « test failure allowlist » de
  `docs/campaigns/phase4/spec.md` peuvent être remplacés, et leur garantie non obsolète doit être conservée.
- Python **stdlib uniquement** : aucune dépendance nouvelle, `tests/test_stdlib_only.py` reste vert.
- Aucun changement de sandbox, d'équilibrage, de packaging, de CI ni de publication Workshop.

## Leçon de la tentative précédente (échec, 30/11/2026)

Un premier passage a expiré en BUILD après 60 min. Le diff qu'il avait produit est conservé dans
`docs/campaigns/phase4/steps/P8-attempt1.patch` : **base de lecture, pas à appliquer aveuglément** — il
contient un test qui se bloque (`test_p8_bad_response_never_launches[reply11-ready-True]` attend une
réponse « ready » sans borne). Donc :

- **aucune attente non bornée** : chaque boucle d'attente (script généré comme double de test) a un
  délai maximal et un message d'échec ; un double qui reçoit une réponse doit rendre la main ;
- la suite complète doit passer en moins de 20 minutes ; si un test pend, c'est un défaut de l'étape ;
- ne touche aucun fichier hors de la liste de périmètre ci-dessous.

## Constats de la revue précédente, à traiter dans cette étape

La deuxième tentative a été corrigée en revue mais le FIX n'a jamais tourné (quota). Les quatre
constats sont listés dans `docs/campaigns/phase4/steps/P8-review-attempt2.md` : secondes fractionnaires
affichées au lieu de « 90 puis 89 », vérification de numéro copiée à tort dans `Get-Libraries`, test
±300 s vide (il ne remplace qu'une horloge jamais lue), et `go_poll_s`/`go_request_timeout_s` publiés
mais jamais utilisés. Le diff de cette tentative reste lisible dans `P8-attempt2.patch`.

## Risques identifiés

The direct variant is derived from the checked template, so code-removal logic can inadvertently strip the wait; subprocess tests escape Python socket monkeypatches unless their actual requests are confined to loopback; installation success is not permission to launch.

## Vérification

- Gate de l'étape : `/home/chpo/pz-duel/.venv/bin/python -m pytest -q -p no:cacheprovider`
- La **suite complète** doit être verte à la fin de l'étape, pas seulement les tests ajoutés.
- Les critères ci-dessus doivent être prouvés par des tests, pas par une affirmation dans le rapport.

## Commit attendu

`feat(phase4): P8 — Execute the PowerShell readiness/wait gate in both modes` (préfixe `fix`/`test`/`docs` si c'est le contenu réel)
