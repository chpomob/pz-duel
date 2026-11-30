---
name: phase4-p12
step: P12
based-on: docs/campaigns/phase4/plan.md
spec: docs/campaigns/phase4/spec.md
---

# P12 — Enforce RealMatch start gates and remove inactive hold definitions

## Problème

Apply the coordinator's current common-go/start-decision eligibility, timeout/bypass decisions and current two-player presence to `RealMatch` before countdown and again before running, together with existing contract/probe/rules checks. This is the owning integration step for AC3 and AC9; P2–P5 proved coordinator decisions only. Process pending telemetry/disconnects before the final countdown check; current `pump` checks countdown before `_poll_out`, which must not allow a queued disconnect to enter running. Recheck stop/lobby identity under the same lock as transition commitment. Delete remaining inactive hold/release constants, senders, retry/wait definitions, `_hold_commands_to`, `_hold_or_release`, `_take_hold_applied`, capability projection and state reporting after P10 stopped their live use and P11 removed the announcer's held-side argument. Keep the pure `held_player` definitions in engine/state, their shared `HOLD_CALLS` constant and required imports until their last UI/test callers migrate in P13; they must have no live hold-report callers. These formatting-only symbols are the explicit exception to this step's inactive-constant cleanup. Keep unrelated `_suspend_drift`, disconnect grace and server restart rebasing: source inspection confirms `_watch_beats` still calls `_suspend_drift`. Retain P10's running-initialized drift baseline, cancellation and existing absence/death/refusal behavior. Replace remaining intentionally contradictory engine-hold tests while retaining historical journal parsing and normal command/replay guarantees. Run `tests/test_replay.py` and `tests/test_clock.py` unchanged; their standalone evaluator/clock behavior needs verification, not speculative edits.

## Exigences de la spec couvertes

- **R1** — For a normal start, track explicit readiness independently for sides A and B in the current playable lobby, and issue exactly one common go only after both are ready, provided no timeout or bypass awaits a host decision under R4. In host mode the primary lobby action, labeled "Ready", submits the host side's explicit readiness through the protected local action API after local prerequisites succeed; it is enabled even with no connected guest. The local host path and both newly generated invitation launchers must prevent their game connection launches before go. Referee mode must apply the same gate to both remote players without launching a local client. Start the match countdown only while both players are currently observed connected and the existing contract and probe prerequisites have passed; check presence again before entering running, retaining existing cancellation and disconnect rules.
- **R4** — Bound readiness and post-go arrival waiting with top-level `go_timeout_s` in `service/runtime.json`; top-level `go_poll_s` controls start-status polling and top-level `go_request_timeout_s` controls individual readiness/status request deadlines. Ship defaults of 120 seconds, 1 second and 5 seconds respectively, require finite positive values, and preserve the unrelated `upnp.request_timeout_s` setting. At expiration, latch timeout, identify missing readiness or connections, and require the host to cancel or explicitly continue in announced degraded mode. Late valid readiness is recorded as explicit readiness without clearing the latch or issuing go. A readiness-timeout continuation clears that latch and issues the single go even with missing readiness; it records timeout continuation as a degraded cause even if late explicit readiness is now complete. After go, continuation clears the arrival-timeout latch and starts a fresh `go_timeout_s` arrival interval from the decision, restores retrieval of the same go, and never issues another go or repeats a service-managed client launch. Each further arrival expiration latches again, requires another host decision and prevents countdown until resolved. Neither a timeout nor a network error may automatically authorize a launch. A legacy/manual connection before its side completed the supported readiness/go flow is accepted without a kick or refusal based solely on bypassing that flow, immediately marks the start degraded with its side/cause, and, if go has not yet been issued, blocks go pending an explicit host cancel/continue decision available immediately. Before that approval, even two explicit readiness signals cannot issue go. A bypass first observed after go records its cause without recalling the issued go, creating another go or resetting the arrival interval. Bypass continuation allows a currently connected bypassing side to count as implicitly ready without changing its explicit-readiness flag; once each side is explicitly ready or is currently connected with approved bypass, issue the single go unless a timeout is latched. An approval before go does not reset the original readiness deadline. All continuations retain the two-connected-player countdown prerequisite; degraded causes persist through the match.
- **R5** — Remove the mod's pre-match hold behavior entirely: invulnerability, zombie-attack suppression, invisibility, movement locking, needs/health or world-time restoration, multiplier/simulation-step freezing, the client hold channel and its stale-lock handling. Stop advertising hold capability and remove the referee's hold_time/release_time emission, result waiting, retries and live hold reporting. Remove helpers whose only purpose was that protocol. Keep `PauseEmpty=true`, empty-server capability publication and paused-tick communications operational. Preserve legitimate drift suspension/rebasing during disconnects and server restarts; begin the new match's drift baseline at running without depending on a release command. Retain a truthful in-game waiting display and existing announcement behavior without asserting that a connected player is frozen or protected.
- **R7** — Add regression coverage for the new start and replace only assertions that intentionally contradict R1–R6, retaining equivalent unrelated protection for security, replay, contract/probe checks, announcements and platform launch behavior. The service must remain standard-library-only. The default test run must reject accidental non-loopback network access, including readiness/go attempts, while permitting loopback doubles; real-game integration remains explicit opt-in. Deliver a passing full default suite on Python 3.12, 3.13 and 3.14 on Linux and Windows, and preserve the existing build and release workflow checks without broadening their scope.

## Critères d'acceptation de cette étape

Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :

RealMatch-level AC3, AC9 and AC12–AC13: zero/one connected, running-process-only and ready-but-disconnected cases; two late connections while timeout is latched; explicit continuation allowing countdown only with current presence and valid prerequisites; failing contract/probe checks; disconnect queued on the countdown boundary. Own AC3's barriers (b) after both observations before eligibility and (c) before countdown-to-running here; also run the readiness barrier (a) end to end. After cancellation resume delayed work and assert zero subsequent go decisions, new launches or running transitions. Recheck no hold/release emissions in complete normal and degraded matches, running drift baseline despite pre-running age skew, disconnect grace/reconnect/restart rebasing, command replay and existing announcements. Use supported probe/command assertions rather than dropping command-order tests.

Critères de la spec cités, texte intégral :

- **AC3** (R1) — A running client process, 1 connected player, or 2 ready-but-disconnected players cannot start countdown. Countdown becomes eligible only with 2 currently connected players and passing existing contract/probe checks. A disconnect before countdown completion prevents entry to running until the existing presence requirements are satisfied. With controlled transition barriers, accept cancellation (a) after the first readiness but before the second readiness is applied, (b) after both connections are observed but before countdown eligibility is evaluated, and (c) before the final countdown-to-running check. Resume each delayed transition: it produces 0 subsequent go decisions, 0 new client launches and 0 transitions to running for that cancelled attempt.
- **AC9** (R4) — With defaults, advancing a controlled clock to 119 seconds leaves the readiness wait pending; at 120 seconds with one side missing, timeout is visible with the missing side identified and 0 automatic launches. Continuing before go emits exactly 1 degraded go. Repeat expiration relative to go with one connection missing: fresh polls cannot authorize a launch while the arrival timeout is latched. Continue at controlled time C: the latch clears, remaining arrival time is 120 seconds and the same go becomes retrievable, with 0 additional go decisions and 0 duplicate service-managed launches. At C+119 seconds waiting is active; at C+120 with the connection still missing it latches again and requires another cancel/continue decision. A second continuation starts another 120-second interval with the same go. Neither continuation starts countdown with fewer than 2 connected players; even 2 late arrivals cannot start countdown while the latch remains. Cancelling prevents subsequent launch authorization.
- **AC12** (R5) — A regression check of the shipped server/client Lua finds 0 pre-match hold setters, multiplier/clock/health/needs freeze or restoration operations, hold handlers or movement-lock callbacks. A complete normal and degraded match emits 0 hold_time/release_time commands, hold capability claims or live hold-applied/leaked reports. Assertions inspect executable behavior/source rather than accepting a renamed hold mechanism.
- **AC13** (R5) — With 0 online players and no ordinary OnTick, server startup publishes capabilities and paused-tick communications still process a supported non-hold command. Generated server configuration retains `PauseEmpty=true`. Existing disconnect grace, restart drift/rebasing, replay, match announcements and countdown coverage passes without release acknowledgments; a pre-running age difference does not enter the new running drift baseline. The HUD can show waiting while making 0 movement/protection/time-control calls.

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    service/engine.py, service/state.py, tests/test_match.py, tests/test_phase3_p9f21.py, tests/test_phase3_p9f26.py, tests/test_phase4.py

- Ne modifier aucun autre fichier de production. Si un fichier hors liste doit changer, tu t'arrêtes et tu
  l'écris dans le rapport plutôt que de l'éditer.
- Ne supprimer ni affaiblir un test existant. Seuls les tests nommés dans la « test failure allowlist » de
  `docs/campaigns/phase4/spec.md` peuvent être remplacés, et leur garantie non obsolète doit être conservée.
- Python **stdlib uniquement** : aucune dépendance nouvelle, `tests/test_stdlib_only.py` reste vert.
- Aucun changement de sandbox, d'équilibrage, de packaging, de CI ni de publication Workshop.

## Constat du premier passage : diff vide (30/11/2026)

La première tentative a été rejetée `EMPTY_DIFF` : le DEV n'a rien changé, sans doute parce que P10 et
P11 ont déjà absorbé une partie de cette étape (les verrous `go`/`latch` existent dans
`service/engine.py`). **Un diff vide reste un échec.** Si le comportement est déjà là, cette étape doit
au minimum :

- ajouter les tests de régression qui le **prouvent** : barrières AC3 (a) après la première readiness,
  (b) après les deux connexions avant l'éligibilité, (c) avant la transition décompte→running, au niveau
  `RealMatch` et non du seul coordinateur ; intégration du latch d'arrivée AC9 ; zéro émission
  `hold_time`/`release_time` sur un match complet et un match dégradé ; base de dérive prise au
  `running` malgré un écart d'âge avant le départ ;
- écrire `docs/campaigns/phase4/steps/P12-report.md` : ce qui existait déjà, ce qui manquait, et quels
  tests couvrent désormais chaque critère.

## Constats de la revue de la tentative 3, à satisfaire

`docs/campaigns/phase4/steps/P12-review-attempt3.md` liste les cinq constats rendus sur le BUILD
précédent, dont un bloquant : la nouvelle garde de départ cassait des tests existants et le rapport de
l'étape se disait incomplet. Deux autres portent sur des règles du dépôt qu'il ne faut pas casser :
le journal ne s'écrit **jamais** sous le verrou d'état (un fsync y bloquerait `/api/state`), et les
atomes lus en retard ne doivent pas atterrir dans le journal d'avant-match ni en changer l'ordre.
Lis-les avant d'écrire, ils sont la liste de ce que cette étape doit régler.

## Risques identifiés

Broad removal of drift helpers causes unrelated forfeits; countdown order can use stale presence; changing command sequence numbers must remain consistent with replay, not be papered over by weakened assertions.

## Vérification

- Gate de l'étape : `/home/chpo/pz-duel/.venv/bin/python -m pytest -q -p no:cacheprovider`
- La **suite complète** doit être verte à la fin de l'étape, pas seulement les tests ajoutés.
- Les critères ci-dessus doivent être prouvés par des tests, pas par une affirmation dans le rapport.

## Commit attendu

`feat(phase4): P12 — Enforce RealMatch start gates and remove inactive hold definitions` (préfixe `fix`/`test`/`docs` si c'est le contenu réel)
