---
name: phase4-p5
step: P5
based-on: docs/campaigns/phase4/plan.md
spec: docs/campaigns/phase4/spec.md
---

# P5 — Make lifecycle invalidation and cancellation atomic

## Problème

Limit this iteration to lifecycle identity and invalidation. Scope readiness operations and asynchronous result application to the originating lobby identity. Revoke live invitation/start authority on cancel, error, shutdown and rematch before delayed work can apply; initialize fresh flags/go/deadlines/causes for each new lobby. Retain game credentials on rematch while rotating phase-4 authority. Preserve degraded causes through the active match, then discard live coordination state on termination, recording secret-free invalidation evidence exactly once in the journal. Readiness/go, timeout/continuation and bypass/approval records belong to their transition owners P2, P3 and P4, respectively. P6 owns listener availability/shutdown; P7 owns launcher bytes/code rotation; P9 owns host preparation/dispatch reservations; P12 owns `RealMatch` transition barriers. These later checks must not be claimed as passing in P5.

## Exigences de la spec couvertes

- **R1** — For a normal start, track explicit readiness independently for sides A and B in the current playable lobby, and issue exactly one common go only after both are ready, provided no timeout or bypass awaits a host decision under R4. In host mode the primary lobby action, labeled "Ready", submits the host side's explicit readiness through the protected local action API after local prerequisites succeed; it is enabled even with no connected guest. The local host path and both newly generated invitation launchers must prevent their game connection launches before go. Referee mode must apply the same gate to both remote players without launching a local client. Start the match countdown only while both players are currently observed connected and the existing contract and probe prerequisites have passed; check presence again before entering running, retaining existing cancellation and disconnect rules.
- **R2** — Provide guest readiness submission and go-status retrieval on the existing share listener, authorized for the invitation's side and current lobby. Duplicate readiness submissions and repeated status reads must be idempotent, including concurrent requests. Keep the single go available until both sides have connected or the lobby is otherwise terminated, suspending fresh launch authorization while an arrival timeout is latched under R4. Cancellation, error, service shutdown and rematch must invalidate the old readiness/go authority and discard its state; a request accepted before invalidation must not affect a later duel. Rematch retains game credentials for legacy/manual joins but provides new phase-4 launchers and verification codes for the new lobby. The invitation's rematch note, lobby and documentation must explicitly tell users to download and send the new phase-4 file and optional code; they must distinguish reusable legacy files from lobby-specific phase-4 files. Preserve bounded request handling, connection limits, no-store responses, token/password redaction, and local API Host/Origin protections. Invalid, expired, malformed or wrong-side requests must not mutate readiness or reveal the other side's credentials.
- **R6** — Publish a coherent start view in `/api/state` covering each side's explicit and approved implicit readiness, common go status, current connected presence, applicable deadline/remaining time, timeout latch, pending host decision, and degraded status with explicit causes. Guest status responses must provide the same applicable phase, latch and remaining time without exposing the other side's credentials. Display that state in the lobby and record readiness, go, timeouts, bypasses and degraded-continuation decisions in the match journal with side/cause where applicable, excluding invitation secrets. The host-mode primary action is "Ready" and enabled when the local side can become ready, then "Waiting for opponent readiness" and disabled while awaiting the other side, then "Starting the game" and disabled after go while the single launch proceeds; cancellation, bypass and timeout decisions remain separately accessible. Referee mode reports both remote readiness states without offering a local launch. Start-related lobby/HUD copy must describe waiting or departure without claiming a connected player is frozen or protected, and the lobby must display "Once a player connects, their world runs and can injure them before countdown." Repeated polling must not add duplicate transition records or repeat launch actions. Mock mode must expose and exercise the same user-visible progression without opening real game clients or external network connections.

## Critères d'acceptation de cette étape

Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :

Coordinator portions of AC3/AC5: cancel after first readiness before delayed second application, then resume with no go or authorization; replay a previously admitted coordinator operation against a fresh lobby and assert no mutation. Cover cancel, error, shutdown and rematch with fresh state and retained rematch passwords/new authority. Move AC11's legacy reconnect-on-rematch case here: an observed connection using retained credentials is accepted, repeats explicit bypass approval, and cannot use the old lobby's phase-4 authority; P7/P8 add refreshed-byte/code and saved-file execution assertions. Add focused journal coverage for invalidation idempotence, secret exclusion and preserved historical evidence. Do not assert HTTP listener behavior, generated-file rotation, process dispatch or countdown/running integration before their owning steps.

Critères de la spec cités, texte intégral :

- **AC3** (R1) — A running client process, 1 connected player, or 2 ready-but-disconnected players cannot start countdown. Countdown becomes eligible only with 2 currently connected players and passing existing contract/probe checks. A disconnect before countdown completion prevents entry to running until the existing presence requirements are satisfied. With controlled transition barriers, accept cancellation (a) after the first readiness but before the second readiness is applied, (b) after both connections are observed but before countdown eligibility is evaluated, and (c) before the final countdown-to-running check. Resume each delayed transition: it produces 0 subsequent go decisions, 0 new client launches and 0 transitions to running for that cancelled attempt.
- **AC5** (R2) — Before the arrival deadline, delay one side's first go poll until after the other has fetched go and connected; the delayed side can still retrieve go. After cancel, error, shutdown or rematch, replay the old readiness/status requests, including an already accepted request: none can authorize or mutate the new lobby. In a fresh rematch the 2 explicit readiness flags and go begin unset, game credentials are retained, and the new phase-4 launcher bytes and optional verification code differ from the previous lobby's. Execute the saved phase-4 file against the rematch: it launches 0 clients and instructs the guest to obtain the new file and optional code. The rematch note and rendered invitation distinguish that requirement from legacy-file reuse. Existing bounded-reader, per-peer connection, redaction and local API protection tests remain effective for the added routes.
- **AC11** (R4) — Run a pre-phase-4 launcher fixture or an equivalent observed manual connection before go. The service records an early/legacy bypass with its side, never kicks or refuses the duel solely for that bypass, exposes a persistent degraded cause, and immediately offers host cancel/continue. With the other side explicitly ready but before approval there are 0 go decisions; repeat with both sides explicitly ready and still obtain 0 go decisions. Approve continuation while the bypassing side is connected and before timeout: its implicit readiness becomes true, its explicit flag stays false if never submitted, and the other ready side can retrieve exactly 1 common go. Repeat approval before the other side becomes ready: go waits for that readiness, with the original readiness deadline unchanged. The resulting duel still requires both connections and existing match prerequisites; its cause remains visible after both connect. A previously distributed legacy launcher remains usable on rematch with retained game credentials and repeats this approval flow, while stale phase-4 authority remains invalid.

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    service/engine.py, service/state.py, tests/test_phase4.py, tests/test_journal.py

- Ne modifier aucun autre fichier de production. Si un fichier hors liste doit changer, tu t'arrêtes et tu
  l'écris dans le rapport plutôt que de l'éditer.
- Ne supprimer ni affaiblir un test existant. Seuls les tests nommés dans la « test failure allowlist » de
  `docs/campaigns/phase4/spec.md` peuvent être remplacés, et leur garantie non obsolète doit être conservée.
- Python **stdlib uniquement** : aucune dépendance nouvelle, `tests/test_stdlib_only.py` reste vert.
- Aucun changement de sandbox, d'équilibrage, de packaging, de CI ni de publication Workshop.

## Risques identifiés

Checking identity only at admission lets delayed work mutate a rematch; resetting fields individually can retain old implicit readiness or degraded causes; duplicate termination paths can double-record invalidation.

## Vérification

- Gate de l'étape : `/home/chpo/pz-duel/.venv/bin/python -m pytest -q -p no:cacheprovider`
- La **suite complète** doit être verte à la fin de l'étape, pas seulement les tests ajoutés.
- Les critères ci-dessus doivent être prouvés par des tests, pas par une affirmation dans le rapport.

## Commit attendu

`feat(phase4): P5 — Make lifecycle invalidation and cancellation atomic` (préfixe `fix`/`test`/`docs` si c'est le contenu réel)
