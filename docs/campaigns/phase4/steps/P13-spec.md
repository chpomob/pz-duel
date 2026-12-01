---
name: phase4-p13
step: P13
based-on: docs/campaigns/phase4/plan.md
spec: docs/campaigns/phase4/spec.md
---

# P13 — Render readiness decisions and migrate the held-player UI tests

## Problème

Replace `holdNotice`/`heldPlayersNotice` and presence-driven primary actions with the coherent start view. Host mode shows enabled `Ready`, then disabled `Waiting for opponent readiness`, then disabled `Starting the game` during the single launch. Offer cancel/continue separately for timeout and unapproved bypass, identify missing sides and persistent degraded causes, and display readiness, approved implicit readiness, presence, phase and service-reported remaining time, using the published `go_poll_s` for start-status polling rather than the existing fixed UI interval. Referee cards show remote readiness without a local-launch action. Include the exact warning: `Once a player connects, their world runs and can injure them before countdown.` Invitation/rematch rendering explains fresh phase-4 files/codes versus reusable legacy files. Render P4/P9's already working mock readiness/actions and simulated arrivals; do not defer mock engine behavior or `test_modes.py` migration to this step. Own the UI-specific P9F21 edits here: replace `notice_script`, the held-player renderer invocation and its Windows-locale wrapper with tests of the actual new waiting/start renderer, retaining user-content escaping and explicit UTF-8 decoding. Remove both final pure `held_player` definitions, their shared `HOLD_CALLS` constant and now-unused imports after those callers migrate. Narrowly update `tests/test_phase3_p9f22.py::test_lobby_says_when_announcements_only_reach_the_chat`, an additional non-allowlisted R5/R6 contradiction: its lobby wiring assertion embeds the removed `${holdNotice()}`. Assert `announceNotice` remains wired into the replacement lobby, preserving its chat/hud branches, escaped reasons, recipient behavior and Node locale checks without weakening them.

## Exigences de la spec couvertes

- **R1** — For a normal start, track explicit readiness independently for sides A and B in the current playable lobby, and issue exactly one common go only after both are ready, provided no timeout or bypass awaits a host decision under R4. In host mode the primary lobby action, labeled "Ready", submits the host side's explicit readiness through the protected local action API after local prerequisites succeed; it is enabled even with no connected guest. The local host path and both newly generated invitation launchers must prevent their game connection launches before go. Referee mode must apply the same gate to both remote players without launching a local client. Start the match countdown only while both players are currently observed connected and the existing contract and probe prerequisites have passed; check presence again before entering running, retaining existing cancellation and disconnect rules.
- **R2** — Provide guest readiness submission and go-status retrieval on the existing share listener, authorized for the invitation's side and current lobby. Duplicate readiness submissions and repeated status reads must be idempotent, including concurrent requests. Keep the single go available until both sides have connected or the lobby is otherwise terminated, suspending fresh launch authorization while an arrival timeout is latched under R4. Cancellation, error, service shutdown and rematch must invalidate the old readiness/go authority and discard its state; a request accepted before invalidation must not affect a later duel. Rematch retains game credentials for legacy/manual joins but provides new phase-4 launchers and verification codes for the new lobby. The invitation's rematch note, lobby and documentation must explicitly tell users to download and send the new phase-4 file and optional code; they must distinguish reusable legacy files from lobby-specific phase-4 files. Preserve bounded request handling, connection limits, no-store responses, token/password redaction, and local API Host/Origin protections. Invalid, expired, malformed or wrong-side requests must not mutate readiness or reveal the other side's credentials.
- **R4** — Bound readiness and post-go arrival waiting with top-level `go_timeout_s` in `service/runtime.json`; top-level `go_poll_s` controls start-status polling and top-level `go_request_timeout_s` controls individual readiness/status request deadlines. Ship defaults of 120 seconds, 1 second and 5 seconds respectively, require finite positive values, and preserve the unrelated `upnp.request_timeout_s` setting. At expiration, latch timeout, identify missing readiness or connections, and require the host to cancel or explicitly continue in announced degraded mode. Late valid readiness is recorded as explicit readiness without clearing the latch or issuing go. A readiness-timeout continuation clears that latch and issues the single go even with missing readiness; it records timeout continuation as a degraded cause even if late explicit readiness is now complete. After go, continuation clears the arrival-timeout latch and starts a fresh `go_timeout_s` arrival interval from the decision, restores retrieval of the same go, and never issues another go or repeats a service-managed client launch. Each further arrival expiration latches again, requires another host decision and prevents countdown until resolved. Neither a timeout nor a network error may automatically authorize a launch. A legacy/manual connection before its side completed the supported readiness/go flow is accepted without a kick or refusal based solely on bypassing that flow, immediately marks the start degraded with its side/cause, and, if go has not yet been issued, blocks go pending an explicit host cancel/continue decision available immediately. Before that approval, even two explicit readiness signals cannot issue go. A bypass first observed after go records its cause without recalling the issued go, creating another go or resetting the arrival interval. Bypass continuation allows a currently connected bypassing side to count as implicitly ready without changing its explicit-readiness flag; once each side is explicitly ready or is currently connected with approved bypass, issue the single go unless a timeout is latched. An approval before go does not reset the original readiness deadline. All continuations retain the two-connected-player countdown prerequisite; degraded causes persist through the match.
- **R5** — Remove the mod's pre-match hold behavior entirely: invulnerability, zombie-attack suppression, invisibility, movement locking, needs/health or world-time restoration, multiplier/simulation-step freezing, the client hold channel and its stale-lock handling. Stop advertising hold capability and remove the referee's hold_time/release_time emission, result waiting, retries and live hold reporting. Remove helpers whose only purpose was that protocol. Keep `PauseEmpty=true`, empty-server capability publication and paused-tick communications operational. Preserve legitimate drift suspension/rebasing during disconnects and server restarts; begin the new match's drift baseline at running without depending on a release command. Retain a truthful in-game waiting display and existing announcement behavior without asserting that a connected player is frozen or protected.
- **R6** — Publish a coherent start view in `/api/state` covering each side's explicit and approved implicit readiness, common go status, current connected presence, applicable deadline/remaining time, timeout latch, pending host decision, and degraded status with explicit causes. Guest status responses must provide the same applicable phase, latch and remaining time without exposing the other side's credentials. Display that state in the lobby and record readiness, go, timeouts, bypasses and degraded-continuation decisions in the match journal with side/cause where applicable, excluding invitation secrets. The host-mode primary action is "Ready" and enabled when the local side can become ready, then "Waiting for opponent readiness" and disabled while awaiting the other side, then "Starting the game" and disabled after go while the single launch proceeds; cancellation, bypass and timeout decisions remain separately accessible. Referee mode reports both remote readiness states without offering a local launch. Start-related lobby/HUD copy must describe waiting or departure without claiming a connected player is frozen or protected, and the lobby must display "Once a player connects, their world runs and can injure them before countdown." Repeated polling must not add duplicate transition records or repeat launch actions. Mock mode must expose and exercise the same user-visible progression without opening real game clients or external network connections.

## Critères d'acceptation de cette étape

Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :

AC1–AC2, AC5 and AC14: render unready, one-ready, go, partial arrival, timeout, bypass and continuation snapshots; assert exact labels, enablement, warning, rematch guidance and no protection claims. Exercise host/referee mock UI flows over P4/P9's coordinator, expired intervals, duplicate polls/actions and cancel without real process/network operations. Run the setup, modes, P9F21 and P9F22 modules together; no test may slice or call removed hold UI symbols. Preserve one-primary-action, escaped-user-content, announceNotice chat/hud branching and cp1252-host/UTF-8-output guarantees while replacing only the obsolete hold/presence wiring.

Critères de la spec cités, texte intégral :

- **AC1** (R1) — In host mode without a timeout or bypass, exercise both readiness orders using the enabled "Ready" primary action to mark A explicitly ready, including with 0 connected players. With 0 or 1 explicitly ready sides, there are 0 go decisions and 0 game connection launches. With 2 ready sides there is exactly 1 go, and both supported launch paths can proceed without either requiring an already connected opponent. Duplicate readiness/action calls produce no second go or duplicate local client.
- **AC2** (R1) — In referee mode, A and B independently become ready through their own launchers; both observe the same go decision, neither launches before it, and the operator launches 0 local clients. Existing side-specific invitation credentials remain isolated.
- **AC5** (R2) — Before the arrival deadline, delay one side's first go poll until after the other has fetched go and connected; the delayed side can still retrieve go. After cancel, error, shutdown or rematch, replay the old readiness/status requests, including an already accepted request: none can authorize or mutate the new lobby. In a fresh rematch the 2 explicit readiness flags and go begin unset, game credentials are retained, and the new phase-4 launcher bytes and optional verification code differ from the previous lobby's. Execute the saved phase-4 file against the rematch: it launches 0 clients and instructs the guest to obtain the new file and optional code. The rematch note and rendered invitation distinguish that requirement from legacy-file reuse. Existing bounded-reader, per-peer connection, redaction and local API protection tests remain effective for the added routes.
- **AC14** (R6) — Inspect snapshots, rendered lobby and journal at unready, one-ready, both-ready/go, partial-arrival, timeout, legacy-bypass and explicit-degraded-continuation states. Each exposes consistent explicit/implicit readiness, presence, remaining time, latch and pending decision, with explicit degraded causes when applicable; repeated reads add 0 extra transition records and 0 launches. Guest status agrees on phase, latch and remaining seconds. In host mode the primary action is enabled "Ready" before A is ready regardless of B's presence, disabled "Waiting for opponent readiness" after A alone is ready, and disabled "Starting the game" during the go-triggered launch. Timeout and unapproved bypass offer cancel/continue. Rendered start-related lobby/HUD text contains 0 affirmative claims that a connected player is frozen, invisible, invulnerable or protected from injury; the lobby contains R6's exact warning sentence. The same sequence is observable in mock mode with 0 real client launches.

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    ui/app.js, service/engine.py, service/state.py, tests/test_setup_flow.py, tests/test_phase3_p9f21.py,
    tests/test_phase3_p9f22.py, tests/test_phase3_p9f26.py, tests/test_match.py, tests/test_phase4.py,
    tests/test_share.py

Périmètre confirmé le 01/12/2026 : `tests/test_phase3_p9f26.py` et `tests/test_match.py` sont
explicitement autorisés. Ils importent et testent encore `held_player` et `HOLD_CALLS` ; retirer ces
helpers sans les migrer laisserait la suite rouge. La migration reste étroite : remplacer les
assertions obsolètes de tenue, conserver leurs garanties non obsolètes.

- Ne modifier aucun autre fichier de production. Si un fichier hors liste doit changer, tu t'arrêtes et tu
  l'écris dans le rapport plutôt que de l'éditer.
- Ne supprimer ni affaiblir un test existant. Seuls les tests nommés dans la « test failure allowlist » de
  `docs/campaigns/phase4/spec.md` peuvent être remplacés, et leur garantie non obsolète doit être conservée.
- Python **stdlib uniquement** : aucune dépendance nouvelle, `tests/test_stdlib_only.py` reste vert.
- Aucun changement de sandbox, d'équilibrage, de packaging, de CI ni de publication Workshop.

## Constat du premier passage : diff vide, alors que le travail reste à faire (01/12/2026)

La boucle a rendu `REJECT — EMPTY_DIFF` : le DEV n'a rien modifié. Vérifié à la main, l'état du dépôt
contredit cette conclusion :

- `ui/app.js` contient toujours `function heldPlayersNotice(hold)` et `function holdNotice()`, appelées
  dans le rendu du lobby (`${holdNotice()}${announceNotice(...)}`) ;
- aucune des chaînes exigées n'existe dans `ui/app.js` : ni `Ready`, ni
  `Waiting for opponent readiness`, ni `Starting the game`, ni la phrase exacte
  `Once a player connects, their world runs and can injure them before countdown.` ;
- `tests/test_phase3_p9f21.py` découpe encore `ui/app.js` sur `"function holdNotice() {"`.

Un diff vide est donc un échec. Commence par ces quatre points, puis migre les tests P9F21/P9F22 comme
décrit ci-dessus.

## Risques identifiés

UI recomputation can drift from server decisions or treat connection as explicit readiness; mock shortcuts can conceal the real flow; repeated render/action handling must not dispatch duplicate launches.

## Vérification

- Gate de l'étape : `/home/chpo/pz-duel/.venv/bin/python -m pytest -q -p no:cacheprovider`
- La **suite complète** doit être verte à la fin de l'étape, pas seulement les tests ajoutés.
- Les critères ci-dessus doivent être prouvés par des tests, pas par une affirmation dans le rapport.

## Commit attendu

`feat(phase4): P13 — Render readiness decisions and migrate the held-player UI tests` (préfixe `fix`/`test`/`docs` si c'est le contenu réel)
