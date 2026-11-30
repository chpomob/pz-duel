---
name: phase4-p4
step: P4
based-on: docs/campaigns/phase4/plan.md
spec: docs/campaigns/phase4/spec.md
---

# P4 — Detect and approve legacy/manual bypasses

## Problème

Feed observed server connections into the start coordinator and detect a side that connects without completing its supported readiness/go flow. Accept that connection, attach a persistent side-specific bypass cause, and immediately expose a host cancel/continue decision if go is not issued. Both explicit readiness flags must still be unable to bypass that decision. Approval permits a currently connected bypassing side to count implicitly ready while leaving explicit readiness unchanged. Approval before the other side is ready preserves the original readiness deadline; expired readiness still requires the timeout decision. Reconcile simultaneous timeout and bypass conditions explicitly so no unresolved pre-go decision can authorize launch. A bypass after go adds its cause without replacing go, resetting the interval or recalling launches. Journal bypass/approval transitions here. In the same iteration replace mock's automatic early host connection in `_phase_lobby` with readiness, common go, simulated authorization/launch and separately observed arrivals. Make mock `simulate_join` exercise a supported simulated participant through readiness/status before its arrival; deliberate manual/early observations remain separate bypass test inputs. Reuse the coordinator without real clients, listeners or address discovery. Until P9 exposes host readiness actions, mock tests drive host readiness through the coordinator directly; update their fixtures and stop-before-countdown setup now rather than waiting for P13.

## Exigences de la spec couvertes

- **R1** — For a normal start, track explicit readiness independently for sides A and B in the current playable lobby, and issue exactly one common go only after both are ready, provided no timeout or bypass awaits a host decision under R4. In host mode the primary lobby action, labeled "Ready", submits the host side's explicit readiness through the protected local action API after local prerequisites succeed; it is enabled even with no connected guest. The local host path and both newly generated invitation launchers must prevent their game connection launches before go. Referee mode must apply the same gate to both remote players without launching a local client. Start the match countdown only while both players are currently observed connected and the existing contract and probe prerequisites have passed; check presence again before entering running, retaining existing cancellation and disconnect rules.
- **R4** — Bound readiness and post-go arrival waiting with top-level `go_timeout_s` in `service/runtime.json`; top-level `go_poll_s` controls start-status polling and top-level `go_request_timeout_s` controls individual readiness/status request deadlines. Ship defaults of 120 seconds, 1 second and 5 seconds respectively, require finite positive values, and preserve the unrelated `upnp.request_timeout_s` setting. At expiration, latch timeout, identify missing readiness or connections, and require the host to cancel or explicitly continue in announced degraded mode. Late valid readiness is recorded as explicit readiness without clearing the latch or issuing go. A readiness-timeout continuation clears that latch and issues the single go even with missing readiness; it records timeout continuation as a degraded cause even if late explicit readiness is now complete. After go, continuation clears the arrival-timeout latch and starts a fresh `go_timeout_s` arrival interval from the decision, restores retrieval of the same go, and never issues another go or repeats a service-managed client launch. Each further arrival expiration latches again, requires another host decision and prevents countdown until resolved. Neither a timeout nor a network error may automatically authorize a launch. A legacy/manual connection before its side completed the supported readiness/go flow is accepted without a kick or refusal based solely on bypassing that flow, immediately marks the start degraded with its side/cause, and, if go has not yet been issued, blocks go pending an explicit host cancel/continue decision available immediately. Before that approval, even two explicit readiness signals cannot issue go. A bypass first observed after go records its cause without recalling the issued go, creating another go or resetting the arrival interval. Bypass continuation allows a currently connected bypassing side to count as implicitly ready without changing its explicit-readiness flag; once each side is explicitly ready or is currently connected with approved bypass, issue the single go unless a timeout is latched. An approval before go does not reset the original readiness deadline. All continuations retain the two-connected-player countdown prerequisite; degraded causes persist through the match.
- **R6** — Publish a coherent start view in `/api/state` covering each side's explicit and approved implicit readiness, common go status, current connected presence, applicable deadline/remaining time, timeout latch, pending host decision, and degraded status with explicit causes. Guest status responses must provide the same applicable phase, latch and remaining time without exposing the other side's credentials. Display that state in the lobby and record readiness, go, timeouts, bypasses and degraded-continuation decisions in the match journal with side/cause where applicable, excluding invitation secrets. The host-mode primary action is "Ready" and enabled when the local side can become ready, then "Waiting for opponent readiness" and disabled while awaiting the other side, then "Starting the game" and disabled after go while the single launch proceeds; cancellation, bypass and timeout decisions remain separately accessible. Referee mode reports both remote readiness states without offering a local launch. Start-related lobby/HUD copy must describe waiting or departure without claiming a connected player is frozen or protected, and the lobby must display "Once a player connects, their world runs and can injure them before countdown." Repeated polling must not add duplicate transition records or repeat launch actions. Mock mode must expose and exercise the same user-visible progression without opening real game clients or external network connections.

## Critères d'acceptation de cette étape

Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :

Coordinator/observation portions of AC11 and AC14: one and two explicit-ready signals while bypass approval is pending, approval before/after other readiness, disconnect of an approved bypass before go removes its effective implicit readiness, timeout combined with bypass, repeated telemetry without duplicate cause records, and late post-go bypass. Assert no kick/refusal solely for bypass and the coordinator still requires two current connections. Run `tests/test_modes.py` now: normal host/referee mock flow reaches go before simulated arrivals, deliberate early arrival creates a decision, and cancellation still prevents mock countdown. Preserve mock labels, real-mode rejection, idle watchdog and zero real launches/network operations. Rematch-specific legacy reconnection belongs to P5; actual `RealMatch` countdown/running barriers belong to P12.

Critères de la spec cités, texte intégral :

- **AC11** (R4) — Run a pre-phase-4 launcher fixture or an equivalent observed manual connection before go. The service records an early/legacy bypass with its side, never kicks or refuses the duel solely for that bypass, exposes a persistent degraded cause, and immediately offers host cancel/continue. With the other side explicitly ready but before approval there are 0 go decisions; repeat with both sides explicitly ready and still obtain 0 go decisions. Approve continuation while the bypassing side is connected and before timeout: its implicit readiness becomes true, its explicit flag stays false if never submitted, and the other ready side can retrieve exactly 1 common go. Repeat approval before the other side becomes ready: go waits for that readiness, with the original readiness deadline unchanged. The resulting duel still requires both connections and existing match prerequisites; its cause remains visible after both connect. A previously distributed legacy launcher remains usable on rematch with retained game credentials and repeats this approval flow, while stale phase-4 authority remains invalid.
- **AC14** (R6) — Inspect snapshots, rendered lobby and journal at unready, one-ready, both-ready/go, partial-arrival, timeout, legacy-bypass and explicit-degraded-continuation states. Each exposes consistent explicit/implicit readiness, presence, remaining time, latch and pending decision, with explicit degraded causes when applicable; repeated reads add 0 extra transition records and 0 launches. Guest status agrees on phase, latch and remaining seconds. In host mode the primary action is enabled "Ready" before A is ready regardless of B's presence, disabled "Waiting for opponent readiness" after A alone is ready, and disabled "Starting the game" during the go-triggered launch. Timeout and unapproved bypass offer cancel/continue. Rendered start-related lobby/HUD text contains 0 affirmative claims that a connected player is frozen, invisible, invulnerable or protected from injury; the lobby contains R6's exact warning sentence. The same sequence is observable in mock mode with 0 real client launches.

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    service/engine.py, service/state.py, tests/test_phase4.py, tests/test_match.py, tests/test_modes.py

- Ne modifier aucun autre fichier de production. Si un fichier hors liste doit changer, tu t'arrêtes et tu
  l'écris dans le rapport plutôt que de l'éditer.
- Ne supprimer ni affaiblir un test existant. Seuls les tests nommés dans la « test failure allowlist » de
  `docs/campaigns/phase4/spec.md` peuvent être remplacés, et leur garantie non obsolète doit être conservée.
- Python **stdlib uniquement** : aucune dépendance nouvelle, `tests/test_stdlib_only.py` reste vert.
- Aucun changement de sandbox, d'équilibrage, de packaging, de CI ni de publication Workshop.

## Leçon de la tentative précédente (échec, 30/11/2026)

Une première tentative a été approuvée par la revue puis **rejetée par le gate** : la suite complète a
produit une grappe de `E`/`F` vers 86 % puis a **expiré** (1 h). Le premier échec reproductible est
`tests/test_servers.py::test_server_crash_on_match_launch_is_an_error`, qui meurt sur
`invalidation refusée : Port 52628/UDP (game du serveur A) déjà lié` : un écouteur (ou un serveur doublé)
lancé par un test précédent reste lié. Donc :

- tout écouteur, fil ou serveur doublé démarré par un test doit être fermé dans un `finally`, y compris
  quand le chemin d'erreur rend la main tôt ; un état d'erreur ne doit pas court-circuiter l'arrêt ;
- la suite complète doit passer en moins de 20 minutes, sans port lié résiduel (le préflight doit
  réussir après chaque test qui démarre quelque chose) ;
- la tentative avait aussi modifié `docs/campaigns/phase4/steps/P9-spec.md`, hors périmètre : ne touche
  aucun fichier hors de la liste ci-dessous, pas même une spec d'étape future.

## Risques identifiés

Treating any connection as implicit readiness silently authorizes degraded play; preserving implicit readiness after disconnect breaks the current-presence condition; a bypass discovered late must not restart the arrival clock.

## Vérification

- Gate de l'étape : `/home/chpo/pz-duel/.venv/bin/python -m pytest -q -p no:cacheprovider`
- La **suite complète** doit être verte à la fin de l'étape, pas seulement les tests ajoutés.
- Les critères ci-dessus doivent être prouvés par des tests, pas par une affirmation dans le rapport.

## Commit attendu

`feat(phase4): P4 — Detect and approve legacy/manual bypasses` (préfixe `fix`/`test`/`docs` si c'est le contenu réel)
