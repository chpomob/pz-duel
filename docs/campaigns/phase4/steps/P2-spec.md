---
name: phase4-p2
step: P2
based-on: docs/campaigns/phase4/plan.md
spec: docs/campaigns/phase4/spec.md
---

# P2 — Implement normal readiness and one common go

## Problème

Implement engine operations for current-lobby readiness and status, serialized under the engine lock. Start the readiness interval exactly when the playable lobby opens. Apply readiness once per side, preserve explicit flags independently of presence, and issue one common go only after both effective readiness conditions hold and neither timeout nor bypass decision is pending. Issuance starts the arrival interval. Expose reusable status projections for the local API and side-filtered share response, including configured polling/request durations without internal invitation secrets. Implement atomic transition records through the existing journal-writing path; snapshots do not append readiness/go records repeatedly. Launch dispatch integration follows in P9; this step tests the coordinator directly without starting a game.

## Exigences de la spec couvertes

- **R1** — For a normal start, track explicit readiness independently for sides A and B in the current playable lobby, and issue exactly one common go only after both are ready, provided no timeout or bypass awaits a host decision under R4. In host mode the primary lobby action, labeled "Ready", submits the host side's explicit readiness through the protected local action API after local prerequisites succeed; it is enabled even with no connected guest. The local host path and both newly generated invitation launchers must prevent their game connection launches before go. Referee mode must apply the same gate to both remote players without launching a local client. Start the match countdown only while both players are currently observed connected and the existing contract and probe prerequisites have passed; check presence again before entering running, retaining existing cancellation and disconnect rules.
- **R2** — Provide guest readiness submission and go-status retrieval on the existing share listener, authorized for the invitation's side and current lobby. Duplicate readiness submissions and repeated status reads must be idempotent, including concurrent requests. Keep the single go available until both sides have connected or the lobby is otherwise terminated, suspending fresh launch authorization while an arrival timeout is latched under R4. Cancellation, error, service shutdown and rematch must invalidate the old readiness/go authority and discard its state; a request accepted before invalidation must not affect a later duel. Rematch retains game credentials for legacy/manual joins but provides new phase-4 launchers and verification codes for the new lobby. The invitation's rematch note, lobby and documentation must explicitly tell users to download and send the new phase-4 file and optional code; they must distinguish reusable legacy files from lobby-specific phase-4 files. Preserve bounded request handling, connection limits, no-store responses, token/password redaction, and local API Host/Origin protections. Invalid, expired, malformed or wrong-side requests must not mutate readiness or reveal the other side's credentials.
- **R6** — Publish a coherent start view in `/api/state` covering each side's explicit and approved implicit readiness, common go status, current connected presence, applicable deadline/remaining time, timeout latch, pending host decision, and degraded status with explicit causes. Guest status responses must provide the same applicable phase, latch and remaining time without exposing the other side's credentials. Display that state in the lobby and record readiness, go, timeouts, bypasses and degraded-continuation decisions in the match journal with side/cause where applicable, excluding invitation secrets. The host-mode primary action is "Ready" and enabled when the local side can become ready, then "Waiting for opponent readiness" and disabled while awaiting the other side, then "Starting the game" and disabled after go while the single launch proceeds; cancellation, bypass and timeout decisions remain separately accessible. Referee mode reports both remote readiness states without offering a local launch. Start-related lobby/HUD copy must describe waiting or departure without claiming a connected player is frozen or protected, and the lobby must display "Once a player connects, their world runs and can injure them before countdown." Repeated polling must not add duplicate transition records or repeat launch actions. Mock mode must expose and exercise the same user-visible progression without opening real game clients or external network connections.

## Critères d'acceptation de cette étape

Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :

Coordinator-level portions of AC1–AC2, AC4 and AC14: both readiness orders at zero connections, zero/one ready with zero go, duplicate and concurrent readiness with exactly one go, consistent side-filtered status, host/referee modes, and repeated reads with no duplicate transition records. With two ready disconnected sides the coordinator's start-eligibility projection is false. No `RealMatch` countdown transition is asserted here; P12 owns that integration.

Critères de la spec cités, texte intégral :

- **AC1** (R1) — In host mode without a timeout or bypass, exercise both readiness orders using the enabled "Ready" primary action to mark A explicitly ready, including with 0 connected players. With 0 or 1 explicitly ready sides, there are 0 go decisions and 0 game connection launches. With 2 ready sides there is exactly 1 go, and both supported launch paths can proceed without either requiring an already connected opponent. Duplicate readiness/action calls produce no second go or duplicate local client.
- **AC2** (R1) — In referee mode, A and B independently become ready through their own launchers; both observe the same go decision, neither launches before it, and the operator launches 0 local clients. Existing side-specific invitation credentials remain isolated.
- **AC4** (R2) — Through loopback HTTP, repeat and concurrently submit readiness for one valid invitation and poll go: readiness changes once, pending remains distinguishable from authorized go, and exactly 1 go is published after the required transition. Wrong tokens, wrong-side claims, malformed requests and non-lobby requests produce refusal and leave readiness unchanged; no response includes another side's credentials.
- **AC14** (R6) — Inspect snapshots, rendered lobby and journal at unready, one-ready, both-ready/go, partial-arrival, timeout, legacy-bypass and explicit-degraded-continuation states. Each exposes consistent explicit/implicit readiness, presence, remaining time, latch and pending decision, with explicit degraded causes when applicable; repeated reads add 0 extra transition records and 0 launches. Guest status agrees on phase, latch and remaining seconds. In host mode the primary action is enabled "Ready" before A is ready regardless of B's presence, disabled "Waiting for opponent readiness" after A alone is ready, and disabled "Starting the game" during the go-triggered launch. Timeout and unapproved bypass offer cancel/continue. Rendered start-related lobby/HUD text contains 0 affirmative claims that a connected player is frozen, invisible, invulnerable or protected from injury; the lobby contains R6's exact warning sentence. The same sequence is observable in mock mode with 0 real client launches.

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

Concurrent handler and match-pump calls can issue two go decisions unless transition checks and mutation share one lock; process existence must never substitute for presence or readiness.

## Vérification

- Gate de l'étape : `/home/chpo/pz-duel/.venv/bin/python -m pytest -q -p no:cacheprovider`
- La **suite complète** doit être verte à la fin de l'étape, pas seulement les tests ajoutés.
- Les critères ci-dessus doivent être prouvés par des tests, pas par une affirmation dans le rapport.

## Commit attendu

`feat(phase4): P2 — Implement normal readiness and one common go` (préfixe `fix`/`test`/`docs` si c'est le contenu réel)
