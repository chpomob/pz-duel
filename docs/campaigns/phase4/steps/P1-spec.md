---
name: phase4-p1
step: P1
based-on: docs/campaigns/phase4/plan.md
spec: docs/campaigns/phase4/spec.md
---

# P1 — Validate start timing configuration and publish initial state

## Problème

Add top-level `go_timeout_s=120`, `go_poll_s=1`, and `go_request_timeout_s=5`. Validate actual numeric, finite, strictly positive values with errors naming the key, including runtime mappings injected directly into `Engine`; follow the existing duration-validation style in `service/rules.py`. Preserve `upnp.request_timeout_s=3` and `managed_ini.PauseEmpty=true`. Add defaulted start-view fields to `MatchState` without breaking existing construction, build identity, or password filtering. Specify readiness/arrival/terminal phases and side-neutral public state separately from credentials. `tests/test_phase4.py` is a new file explicitly required by the spec; other listed files already exist.

## Exigences de la spec couvertes

- **R4** — Bound readiness and post-go arrival waiting with top-level `go_timeout_s` in `service/runtime.json`; top-level `go_poll_s` controls start-status polling and top-level `go_request_timeout_s` controls individual readiness/status request deadlines. Ship defaults of 120 seconds, 1 second and 5 seconds respectively, require finite positive values, and preserve the unrelated `upnp.request_timeout_s` setting. At expiration, latch timeout, identify missing readiness or connections, and require the host to cancel or explicitly continue in announced degraded mode. Late valid readiness is recorded as explicit readiness without clearing the latch or issuing go. A readiness-timeout continuation clears that latch and issues the single go even with missing readiness; it records timeout continuation as a degraded cause even if late explicit readiness is now complete. After go, continuation clears the arrival-timeout latch and starts a fresh `go_timeout_s` arrival interval from the decision, restores retrieval of the same go, and never issues another go or repeats a service-managed client launch. Each further arrival expiration latches again, requires another host decision and prevents countdown until resolved. Neither a timeout nor a network error may automatically authorize a launch. A legacy/manual connection before its side completed the supported readiness/go flow is accepted without a kick or refusal based solely on bypassing that flow, immediately marks the start degraded with its side/cause, and, if go has not yet been issued, blocks go pending an explicit host cancel/continue decision available immediately. Before that approval, even two explicit readiness signals cannot issue go. A bypass first observed after go records its cause without recalling the issued go, creating another go or resetting the arrival interval. Bypass continuation allows a currently connected bypassing side to count as implicitly ready without changing its explicit-readiness flag; once each side is explicitly ready or is currently connected with approved bypass, issue the single go unless a timeout is latched. An approval before go does not reset the original readiness deadline. All continuations retain the two-connected-player countdown prerequisite; degraded causes persist through the match.
- **R6** — Publish a coherent start view in `/api/state` covering each side's explicit and approved implicit readiness, common go status, current connected presence, applicable deadline/remaining time, timeout latch, pending host decision, and degraded status with explicit causes. Guest status responses must provide the same applicable phase, latch and remaining time without exposing the other side's credentials. Display that state in the lobby and record readiness, go, timeouts, bypasses and degraded-continuation decisions in the match journal with side/cause where applicable, excluding invitation secrets. The host-mode primary action is "Ready" and enabled when the local side can become ready, then "Waiting for opponent readiness" and disabled while awaiting the other side, then "Starting the game" and disabled after go while the single launch proceeds; cancellation, bypass and timeout decisions remain separately accessible. Referee mode reports both remote readiness states without offering a local launch. Start-related lobby/HUD copy must describe waiting or departure without claiming a connected player is frozen or protected, and the lobby must display "Once a player connects, their world runs and can injure them before countdown." Repeated polling must not add duplicate transition records or repeat launch actions. Mock mode must expose and exercise the same user-visible progression without opening real game clients or external network connections.
- **R7** — Add regression coverage for the new start and replace only assertions that intentionally contradict R1–R6, retaining equivalent unrelated protection for security, replay, contract/probe checks, announcements and platform launch behavior. The service must remain standard-library-only. The default test run must reject accidental non-loopback network access, including readiness/go attempts, while permitting loopback doubles; real-game integration remains explicit opt-in. Deliver a passing full default suite on Python 3.12, 3.13 and 3.14 on Linux and Windows, and preserve the existing build and release workflow checks without broadening their scope.

## Critères d'acceptation de cette étape

Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :

AC10: defaults, 12/0.25/2 overrides, zero, negative, NaN, infinities, booleans, strings and overflow-sized values. AC14: fresh state has two false explicit/implicit flags, no go/deadline/latch/causes and no shared mutable defaults. Preserve build stamps and server fixture construction; verify UPnP retains its independent setting. Extend `tests/test_modes.py::test_api_backward_compatible`'s exact state-key expectation for the new start projection in this step, preserving all existing keys and value checks.

Critères de la spec cités, texte intégral :

- **AC10** (R4) — Override top-level `go_timeout_s`, `go_poll_s` and `go_request_timeout_s` to 12 seconds, 0.25 seconds and 2 seconds respectively; readiness/arrival intervals including renewed intervals, status poll cadence and readiness/status request bounds in host and guest paths follow those values, while `upnp.request_timeout_s` retains its separate 3-second default. Zero, negative and non-finite values for each go setting are rejected with a configuration error identifying the key. Submit the missing side's valid readiness after a latched readiness timeout: its explicit flag becomes true exactly once, timeout stays latched and 0 go decisions occur. Host continuation then emits exactly 1 go, records a timeout-continuation degraded cause, and retains both explicit readiness flags; the guest recovery instructions match AC8.
- **AC14** (R6) — Inspect snapshots, rendered lobby and journal at unready, one-ready, both-ready/go, partial-arrival, timeout, legacy-bypass and explicit-degraded-continuation states. Each exposes consistent explicit/implicit readiness, presence, remaining time, latch and pending decision, with explicit degraded causes when applicable; repeated reads add 0 extra transition records and 0 launches. Guest status agrees on phase, latch and remaining seconds. In host mode the primary action is enabled "Ready" before A is ready regardless of B's presence, disabled "Waiting for opponent readiness" after A alone is ready, and disabled "Starting the game" during the go-triggered launch. Timeout and unapproved bypass offer cancel/continue. Rendered start-related lobby/HUD text contains 0 affirmative claims that a connected player is frozen, invisible, invulnerable or protected from injury; the lobby contains R6's exact warning sentence. The same sequence is observable in mock mode with 0 real client launches.

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    service/runtime.json, service/rules.py, service/engine.py, service/state.py, tests/test_rules.py, tests/test_phase4.py, tests/test_phase3_p9f31.py, tests/test_servers.py, tests/test_modes.py

- Ne modifier aucun autre fichier de production. Si un fichier hors liste doit changer, tu t'arrêtes et tu
  l'écris dans le rapport plutôt que de l'éditer.
- Ne supprimer ni affaiblir un test existant. Seuls les tests nommés dans la « test failure allowlist » de
  `docs/campaigns/phase4/spec.md` peuvent être remplacés, et leur garantie non obsolète doit être conservée.
- Python **stdlib uniquement** : aucune dépendance nouvelle, `tests/test_stdlib_only.py` reste vert.
- Aucun changement de sandbox, d'équilibrage, de packaging, de CI ni de publication Workshop.

## Risques identifiés

Checking only disk-loaded configuration misses injected test/runtime inputs; floats can be positive but non-finite; adding public fields can leak internal authority if serialized indiscriminately.

## Vérification

- Gate de l'étape : `/home/chpo/pz-duel/.venv/bin/python -m pytest -q -p no:cacheprovider`
- La **suite complète** doit être verte à la fin de l'étape, pas seulement les tests ajoutés.
- Les critères ci-dessus doivent être prouvés par des tests, pas par une affirmation dans le rapport.

## Commit attendu

`feat(phase4): P1 — Validate start timing configuration and publish initial state` (préfixe `fix`/`test`/`docs` si c'est le contenu réel)
