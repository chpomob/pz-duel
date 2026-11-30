---
name: phase4-p7
step: P7
based-on: docs/campaigns/phase4/plan.md
spec: docs/campaigns/phase4/spec.md
---

# P7 — Bind generated files and codes to the current invitation

## Problème

Extend `build_launcher` with required validated invitation/wait context; migrate every caller in the inventory below. Embed side, lobby authority, readiness/status locations and all three configured durations as inert validated data in both direct and code-checked variants. Never embed a generation-time deadline. Build bytes once for the exact invitation and derive the optional code from those served bytes. Preserve JOIN marker validation, mod integrity/installation payload, deterministic ordering and secret-safe refusal messages. Update rematch invitation notes to require a fresh phase-4 file and optional code while explaining legacy-file reuse with retained credentials. Adapt `unique_generation` and other launcher wrappers rather than introducing permissive defaults that generate an ungated file.

## Exigences de la spec couvertes

- **R2** — Provide guest readiness submission and go-status retrieval on the existing share listener, authorized for the invitation's side and current lobby. Duplicate readiness submissions and repeated status reads must be idempotent, including concurrent requests. Keep the single go available until both sides have connected or the lobby is otherwise terminated, suspending fresh launch authorization while an arrival timeout is latched under R4. Cancellation, error, service shutdown and rematch must invalidate the old readiness/go authority and discard its state; a request accepted before invalidation must not affect a later duel. Rematch retains game credentials for legacy/manual joins but provides new phase-4 launchers and verification codes for the new lobby. The invitation's rematch note, lobby and documentation must explicitly tell users to download and send the new phase-4 file and optional code; they must distinguish reusable legacy files from lobby-specific phase-4 files. Preserve bounded request handling, connection limits, no-store responses, token/password redaction, and local API Host/Origin protections. Invalid, expired, malformed or wrong-side requests must not mutate readiness or reveal the other side's credentials.
- **R3** — Every newly generated launcher, with or without the optional verification code, must carry the current invitation's readiness/go context and configured durations, register readiness after local launch prerequisites succeed, visibly show the service-reported remaining wait, and obtain a valid go for that invitation before executing its game connection launch. It must use current status from the service rather than starting a new readiness budget when opened; the guest's wall clock must not alter expiry. A pending, malformed, expired or failed response is never permission to connect. On a reported latched timeout the launcher must end the waiting attempt with no launch and tell the guest to contact the host, then reopen the same current-lobby file after the host continues. Reopening may register readiness idempotently and fetch current status, including an already issued valid go. A phase-4 file from an ended lobby must refuse to launch and instruct the guest to obtain the new file and optional code from the host. A network failure must give an actionable explanation and retry/reopen or host-contact guidance; it must not silently launch the game. Preserve the optional SHA-256 code check against the actual served file, refusal on an incorrect code before installation/readiness/launch, input validation, mod integrity and installation behavior, deterministic generation for identical inputs independent of generation time, and the existing launcher size limits.

## Critères d'acceptation de cette étape

Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :

AC5–AC6: identical bytes at generation times 30 seconds apart for identical context in both modes; changed lobby/authority/config/mod changes the appropriate bytes and code; code equals the first 16 SHA-256 hex characters of the exact response body; every line is at most 8,000 bytes and total is below 262,144. Own the rematch byte/code test here: retained game credentials, fresh invitation authority, different served phase-4 bytes and derived code, and new-file/code guidance in the invitation note. Preserve hostile input, password, address/port, tampering and oversized-mod regressions. Replace the explicitly allowlisted old checked-script hash expectation with current byte-integrity coverage.

Critères de la spec cités, texte intégral :

- **AC5** (R2) — Before the arrival deadline, delay one side's first go poll until after the other has fetched go and connected; the delayed side can still retrieve go. After cancel, error, shutdown or rematch, replay the old readiness/status requests, including an already accepted request: none can authorize or mutate the new lobby. In a fresh rematch the 2 explicit readiness flags and go begin unset, game credentials are retained, and the new phase-4 launcher bytes and optional verification code differ from the previous lobby's. Execute the saved phase-4 file against the rematch: it launches 0 clients and instructs the guest to obtain the new file and optional code. The rematch note and rendered invitation distinguish that requirement from legacy-file reuse. Existing bounded-reader, per-peer connection, redaction and local API protection tests remain effective for the added routes.
- **AC6** (R3) — Generate both verification modes at controlled times 30 seconds apart with identical invitation/configuration/mod inputs: the bytes are identical. The script carries the correct invitation authority and configured durations, with no generation-time deadline, and both variants execute readiness/wait before the connection launch. Changing invitation context changes the served bytes and its derived code; the verification code is the first 16 hexadecimal characters of SHA-256 of those exact bytes. Every launcher line is at most 8,000 bytes and the whole launcher is less than 262,144 bytes.

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    service/guest_launcher.py, service/engine.py, tests/test_guest_launcher.py, tests/test_share.py, tests/test_secrets.py

- Ne modifier aucun autre fichier de production. Si un fichier hors liste doit changer, tu t'arrêtes et tu
  l'écris dans le rapport plutôt que de l'éditer.
- Ne supprimer ni affaiblir un test existant. Seuls les tests nommés dans la « test failure allowlist » de
  `docs/campaigns/phase4/spec.md` peuvent être remplacés, et leur garantie non obsolète doit être conservée.
- Python **stdlib uniquement** : aucune dépendance nouvelle, `tests/test_stdlib_only.py` reste vert.
- Aucun changement de sandbox, d'équilibrage, de packaging, de CI ni de publication Workshop.

## Risques identifiés

Hashing a reconstructed variant rather than the downloaded file defeats optional verification; formatting numeric values using machine locale breaks Windows scripts; optional or missing context must not generate a pre-phase-4 launch path.

## Vérification

- Gate de l'étape : `/home/chpo/pz-duel/.venv/bin/python -m pytest -q -p no:cacheprovider`
- La **suite complète** doit être verte à la fin de l'étape, pas seulement les tests ajoutés.
- Les critères ci-dessus doivent être prouvés par des tests, pas par une affirmation dans le rapport.

## Commit attendu

`feat(phase4): P7 — Bind generated files and codes to the current invitation` (préfixe `fix`/`test`/`docs` si c'est le contenu réel)
