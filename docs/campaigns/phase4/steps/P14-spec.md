---
name: phase4-p14
step: P14
based-on: docs/campaigns/phase4/plan.md
spec: docs/campaigns/phase4/spec.md
---

# P14 — Finish shared match fixtures and audit retained coverage

## Problème

Finish the remaining shared `MatchState` and match-start fixture preparation in the four listed files; caller migrations in the other suites belong to their earlier owning steps, not a broad rewrite here. Audit the completed caller inventory across all suites. Prefer fixture helpers that register readiness through real engine/share entry points and emit connection observations through `FakeMod`, rather than setting public snapshot flags. Integrate new start-view defaults and current invitation context in security, server, secret-refusal, build-identity and real-game fixtures. Map every spec test-allowlist entry to its replacement regression; retain unrelated assertions in mixed tests. The existing rematch test must retain unchanged game credentials and changed-token checks while expecting changed phase-4 bytes/code. Additional edits are limited to demonstrated R1–R6 contradictions or necessary fixture setup; no broad skips, relaxed bounds or mocks of the coordinator/launcher under test.

## Exigences de la spec couvertes

- **R1** — For a normal start, track explicit readiness independently for sides A and B in the current playable lobby, and issue exactly one common go only after both are ready, provided no timeout or bypass awaits a host decision under R4. In host mode the primary lobby action, labeled "Ready", submits the host side's explicit readiness through the protected local action API after local prerequisites succeed; it is enabled even with no connected guest. The local host path and both newly generated invitation launchers must prevent their game connection launches before go. Referee mode must apply the same gate to both remote players without launching a local client. Start the match countdown only while both players are currently observed connected and the existing contract and probe prerequisites have passed; check presence again before entering running, retaining existing cancellation and disconnect rules.
- **R2** — Provide guest readiness submission and go-status retrieval on the existing share listener, authorized for the invitation's side and current lobby. Duplicate readiness submissions and repeated status reads must be idempotent, including concurrent requests. Keep the single go available until both sides have connected or the lobby is otherwise terminated, suspending fresh launch authorization while an arrival timeout is latched under R4. Cancellation, error, service shutdown and rematch must invalidate the old readiness/go authority and discard its state; a request accepted before invalidation must not affect a later duel. Rematch retains game credentials for legacy/manual joins but provides new phase-4 launchers and verification codes for the new lobby. The invitation's rematch note, lobby and documentation must explicitly tell users to download and send the new phase-4 file and optional code; they must distinguish reusable legacy files from lobby-specific phase-4 files. Preserve bounded request handling, connection limits, no-store responses, token/password redaction, and local API Host/Origin protections. Invalid, expired, malformed or wrong-side requests must not mutate readiness or reveal the other side's credentials.
- **R3** — Every newly generated launcher, with or without the optional verification code, must carry the current invitation's readiness/go context and configured durations, register readiness after local launch prerequisites succeed, visibly show the service-reported remaining wait, and obtain a valid go for that invitation before executing its game connection launch. It must use current status from the service rather than starting a new readiness budget when opened; the guest's wall clock must not alter expiry. A pending, malformed, expired or failed response is never permission to connect. On a reported latched timeout the launcher must end the waiting attempt with no launch and tell the guest to contact the host, then reopen the same current-lobby file after the host continues. Reopening may register readiness idempotently and fetch current status, including an already issued valid go. A phase-4 file from an ended lobby must refuse to launch and instruct the guest to obtain the new file and optional code from the host. A network failure must give an actionable explanation and retry/reopen or host-contact guidance; it must not silently launch the game. Preserve the optional SHA-256 code check against the actual served file, refusal on an incorrect code before installation/readiness/launch, input validation, mod integrity and installation behavior, deterministic generation for identical inputs independent of generation time, and the existing launcher size limits.
- **R5** — Remove the mod's pre-match hold behavior entirely: invulnerability, zombie-attack suppression, invisibility, movement locking, needs/health or world-time restoration, multiplier/simulation-step freezing, the client hold channel and its stale-lock handling. Stop advertising hold capability and remove the referee's hold_time/release_time emission, result waiting, retries and live hold reporting. Remove helpers whose only purpose was that protocol. Keep `PauseEmpty=true`, empty-server capability publication and paused-tick communications operational. Preserve legitimate drift suspension/rebasing during disconnects and server restarts; begin the new match's drift baseline at running without depending on a release command. Retain a truthful in-game waiting display and existing announcement behavior without asserting that a connected player is frozen or protected.
- **R7** — Add regression coverage for the new start and replace only assertions that intentionally contradict R1–R6, retaining equivalent unrelated protection for security, replay, contract/probe checks, announcements and platform launch behavior. The service must remain standard-library-only. The default test run must reject accidental non-loopback network access, including readiness/go attempts, while permitting loopback doubles; real-game integration remains explicit opt-in. Deliver a passing full default suite on Python 3.12, 3.13 and 3.14 on Linux and Windows, and preserve the existing build and release workflow checks without broadening their scope.

## Critères d'acceptation de cette étape

Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :

Run the four listed modules plus the previously changed launcher/share/security/platform/announcement/setup regression modules together, including the opt-in collection/skip check for `test_integration_pz.py`. Verify replay, security, announcement sequence isolation, Windows secret handling, build identity, contract/probe refusal and wait-helper regressions retain equivalent coverage. Collect the suite to catch removed-helper imports before running tests.

Critères de la spec cités, texte intégral :



## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    tests/test_match.py, tests/test_servers.py, tests/test_integration_pz.py, tests/test_phase3_p9f31.py

- Ne modifier aucun autre fichier de production. Si un fichier hors liste doit changer, tu t'arrêtes et tu
  l'écris dans le rapport plutôt que de l'éditer.
- Ne supprimer ni affaiblir un test existant. Seuls les tests nommés dans la « test failure allowlist » de
  `docs/campaigns/phase4/spec.md` peuvent être remplacés, et leur garantie non obsolète doit être conservée.
- Python **stdlib uniquement** : aucune dépendance nouvelle, `tests/test_stdlib_only.py` reste vert.
- Aucun changement de sandbox, d'équilibrage, de packaging, de CI ni de publication Workshop.

## Risques identifiés

Stale imports fail collection before any new tests run; replacing entire test modules loses unrelated protections; fixture-only changes must not silently turn contract/probe coverage into happy-path tests.

## Vérification

- Gate de l'étape : `/home/chpo/pz-duel/.venv/bin/python -m pytest -q -p no:cacheprovider`
- La **suite complète** doit être verte à la fin de l'étape, pas seulement les tests ajoutés.
- Les critères ci-dessus doivent être prouvés par des tests, pas par une affirmation dans le rapport.

## Commit attendu

`feat(phase4): P14 — Finish shared match fixtures and audit retained coverage` (préfixe `fix`/`test`/`docs` si c'est le contenu réel)
