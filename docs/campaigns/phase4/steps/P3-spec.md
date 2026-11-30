---
name: phase4-p3
step: P3
based-on: docs/campaigns/phase4/plan.md
spec: docs/campaigns/phase4/spec.md
---

# P3 — Add latched deadlines and explicit timeout continuation

## Problème

Reconcile readiness and arrival expiration against the service clock, including before a readiness mutation or authorization response at the boundary. Latch timeout and missing sides once, reject coordinator launch/start eligibility, and retain valid late explicit readiness without clearing the latch. Readiness continuation records a degraded cause and issues the single go even if readiness is missing or has since become complete. Arrival continuation clears that latch, sets a fresh arrival deadline from the decision, and re-exposes the same go without resetting readiness or launching again. Another expiration requires another decision. Refuse continuation outside an applicable decision state; cancellation remains available. Journal timeout and continuation transitions here, without secrets or duplicate read-triggered records. Already delivered go cannot recall a launch in progress. P12 applies these decisions to `RealMatch` countdown/running.

## Exigences de la spec couvertes

- **R4** — Bound readiness and post-go arrival waiting with top-level `go_timeout_s` in `service/runtime.json`; top-level `go_poll_s` controls start-status polling and top-level `go_request_timeout_s` controls individual readiness/status request deadlines. Ship defaults of 120 seconds, 1 second and 5 seconds respectively, require finite positive values, and preserve the unrelated `upnp.request_timeout_s` setting. At expiration, latch timeout, identify missing readiness or connections, and require the host to cancel or explicitly continue in announced degraded mode. Late valid readiness is recorded as explicit readiness without clearing the latch or issuing go. A readiness-timeout continuation clears that latch and issues the single go even with missing readiness; it records timeout continuation as a degraded cause even if late explicit readiness is now complete. After go, continuation clears the arrival-timeout latch and starts a fresh `go_timeout_s` arrival interval from the decision, restores retrieval of the same go, and never issues another go or repeats a service-managed client launch. Each further arrival expiration latches again, requires another host decision and prevents countdown until resolved. Neither a timeout nor a network error may automatically authorize a launch. A legacy/manual connection before its side completed the supported readiness/go flow is accepted without a kick or refusal based solely on bypassing that flow, immediately marks the start degraded with its side/cause, and, if go has not yet been issued, blocks go pending an explicit host cancel/continue decision available immediately. Before that approval, even two explicit readiness signals cannot issue go. A bypass first observed after go records its cause without recalling the issued go, creating another go or resetting the arrival interval. Bypass continuation allows a currently connected bypassing side to count as implicitly ready without changing its explicit-readiness flag; once each side is explicitly ready or is currently connected with approved bypass, issue the single go unless a timeout is latched. An approval before go does not reset the original readiness deadline. All continuations retain the two-connected-player countdown prerequisite; degraded causes persist through the match.
- **R6** — Publish a coherent start view in `/api/state` covering each side's explicit and approved implicit readiness, common go status, current connected presence, applicable deadline/remaining time, timeout latch, pending host decision, and degraded status with explicit causes. Guest status responses must provide the same applicable phase, latch and remaining time without exposing the other side's credentials. Display that state in the lobby and record readiness, go, timeouts, bypasses and degraded-continuation decisions in the match journal with side/cause where applicable, excluding invitation secrets. The host-mode primary action is "Ready" and enabled when the local side can become ready, then "Waiting for opponent readiness" and disabled while awaiting the other side, then "Starting the game" and disabled after go while the single launch proceeds; cancellation, bypass and timeout decisions remain separately accessible. Referee mode reports both remote readiness states without offering a local launch. Start-related lobby/HUD copy must describe waiting or departure without claiming a connected player is frozen or protected, and the lobby must display "Once a player connects, their world runs and can injure them before countdown." Repeated polling must not add duplicate transition records or repeat launch actions. Mock mode must expose and exercise the same user-visible progression without opening real game clients or external network connections.

## Critères d'acceptation de cette étape

Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :

Coordinator-level AC8–AC10: 119/120-second boundaries, 12-second overrides, status at second 30 reports 90 then 89, late readiness after expiry, repeated timeout reads with one journal record, continuation at C reports 120 then expires at C+120, a second continuation keeps the original go, and fresh authorization is suspended while latched. Inject two late connected-presence facts directly into the coordinator and assert its eligibility stays false; telemetry feeding arrives in P4 and actual countdown/running exclusion in P12. Use a controlled monotonic clock rather than sleeps.

Critères de la spec cités, texte intégral :

- **AC8** (R3) — Open a launcher 30 seconds into the default 120-second readiness interval: status reports 90 seconds remaining and the launcher displays 90, then 89 after the service advances 1 second, including with the guest wall clock offset by +300 or -300 seconds. At the service's latched expiration the waiting attempt ends with 0 launches and an instruction to contact the host and reopen this file after continuation. Reopen before continuation: valid readiness is retained but the latch remains, with 0 launches; reopen after continuation during an active arrival interval: obtain the current go and launch exactly 1 client in that successful attempt. Local preparation failure before readiness registration leaves that side unready and reports the local failure.
- **AC10** (R4) — Override top-level `go_timeout_s`, `go_poll_s` and `go_request_timeout_s` to 12 seconds, 0.25 seconds and 2 seconds respectively; readiness/arrival intervals including renewed intervals, status poll cadence and readiness/status request bounds in host and guest paths follow those values, while `upnp.request_timeout_s` retains its separate 3-second default. Zero, negative and non-finite values for each go setting are rejected with a configuration error identifying the key. Submit the missing side's valid readiness after a latched readiness timeout: its explicit flag becomes true exactly once, timeout stays latched and 0 go decisions occur. Host continuation then emits exactly 1 go, records a timeout-continuation degraded cause, and retains both explicit readiness flags; the guest recovery instructions match AC8.

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    service/engine.py, service/state.py, tests/test_phase4.py

- Ne modifier aucun autre fichier de production. Si un fichier hors liste doit changer, tu t'arrêtes et tu
  l'écris dans le rapport plutôt que de l'éditer.
- Ne supprimer ni affaiblir un test existant. Seuls les tests nommés dans la « test failure allowlist » de
  `docs/campaigns/phase4/spec.md` peuvent être remplacés, et leur garantie non obsolète doit être conservée.
- Python **stdlib uniquement** : aucune dépendance nouvelle, `tests/test_stdlib_only.py` reste vert.
- Aucun changement de sandbox, d'équilibrage, de packaging, de CI ni de publication Workshop.

## Risques identifiés

Clearing a latch when readiness/arrival becomes complete bypasses host intent; renewing from the original go time creates an immediately expired interval; a status read racing expiration can incorrectly authorize a fresh launch.

## Vérification

- Gate de l'étape : `/home/chpo/pz-duel/.venv/bin/python -m pytest -q -p no:cacheprovider`
- La **suite complète** doit être verte à la fin de l'étape, pas seulement les tests ajoutés.
- Les critères ci-dessus doivent être prouvés par des tests, pas par une affirmation dans le rapport.

## Commit attendu

`feat(phase4): P3 — Add latched deadlines and explicit timeout continuation` (préfixe `fix`/`test`/`docs` si c'est le contenu réel)
