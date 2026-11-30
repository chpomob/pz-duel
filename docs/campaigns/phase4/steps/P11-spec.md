---
name: phase4-p11
step: P11
based-on: docs/campaigns/phase4/plan.md
spec: docs/campaigns/phase4/spec.md
---

# P11 — Remove client locks and make waiting announcements truthful

## Problème

Delete the client hold channel, stale-lock timer, movement callbacks and release helpers while retaining HUD waiting/announcement behavior. Remove the held-side argument and frozen-message selection from `MatchAnnouncer.waiting`, migrating the engine and all listed test callers. Use truthful waiting/departure wording in both announcement languages, without promising that arrival alone satisfies all start prerequisites. `tests/test_announce.py::test_first_player_in_is_told_why_nothing_moves` currently asserts `waiting_frozen`; this additional observed R5/R6 contradiction must be replaced narrowly, preserving recipient filtering, repeat cadence, wording safety and the two-player silence guarantee. Preserve announcement tones, deduplication, lengths and locale robustness. This completes the client/announcement part of F6.

## Exigences de la spec couvertes

- **R5** — Remove the mod's pre-match hold behavior entirely: invulnerability, zombie-attack suppression, invisibility, movement locking, needs/health or world-time restoration, multiplier/simulation-step freezing, the client hold channel and its stale-lock handling. Stop advertising hold capability and remove the referee's hold_time/release_time emission, result waiting, retries and live hold reporting. Remove helpers whose only purpose was that protocol. Keep `PauseEmpty=true`, empty-server capability publication and paused-tick communications operational. Preserve legitimate drift suspension/rebasing during disconnects and server restarts; begin the new match's drift baseline at running without depending on a release command. Retain a truthful in-game waiting display and existing announcement behavior without asserting that a connected player is frozen or protected.
- **R6** — Publish a coherent start view in `/api/state` covering each side's explicit and approved implicit readiness, common go status, current connected presence, applicable deadline/remaining time, timeout latch, pending host decision, and degraded status with explicit causes. Guest status responses must provide the same applicable phase, latch and remaining time without exposing the other side's credentials. Display that state in the lobby and record readiness, go, timeouts, bypasses and degraded-continuation decisions in the match journal with side/cause where applicable, excluding invitation secrets. The host-mode primary action is "Ready" and enabled when the local side can become ready, then "Waiting for opponent readiness" and disabled while awaiting the other side, then "Starting the game" and disabled after go while the single launch proceeds; cancellation, bypass and timeout decisions remain separately accessible. Referee mode reports both remote readiness states without offering a local launch. Start-related lobby/HUD copy must describe waiting or departure without claiming a connected player is frozen or protected, and the lobby must display "Once a player connects, their world runs and can injure them before countdown." Repeated polling must not add duplicate transition records or repeat launch actions. Mock mode must expose and exercise the same user-visible progression without opening real game clients or external network connections.
- **R7** — Add regression coverage for the new start and replace only assertions that intentionally contradict R1–R6, retaining equivalent unrelated protection for security, replay, contract/probe checks, announcements and platform launch behavior. The service must remain standard-library-only. The default test run must reject accidental non-loopback network access, including readiness/go attempts, while permitting loopback doubles; real-game integration remains explicit opt-in. Deliver a passing full default suite on Python 3.12, 3.13 and 3.14 on Linux and Windows, and preserve the existing build and release workflow checks without broadening their scope.

## Critères d'acceptation de cette étape

Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :

AC12–AC14: old hold messages cannot install movement callbacks or alter players; HUD waiting and match announcements still render and preserve tone/sequence behavior. Execute announcement repeat/recipient checks with truthful copy. Test both locales and absence of affirmative freeze/protection claims in start-related messages.

Critères de la spec cités, texte intégral :

- **AC12** (R5) — A regression check of the shipped server/client Lua finds 0 pre-match hold setters, multiplier/clock/health/needs freeze or restoration operations, hold handlers or movement-lock callbacks. A complete normal and degraded match emits 0 hold_time/release_time commands, hold capability claims or live hold-applied/leaked reports. Assertions inspect executable behavior/source rather than accepting a renamed hold mechanism.
- **AC14** (R6) — Inspect snapshots, rendered lobby and journal at unready, one-ready, both-ready/go, partial-arrival, timeout, legacy-bypass and explicit-degraded-continuation states. Each exposes consistent explicit/implicit readiness, presence, remaining time, latch and pending decision, with explicit degraded causes when applicable; repeated reads add 0 extra transition records and 0 launches. Guest status agrees on phase, latch and remaining seconds. In host mode the primary action is enabled "Ready" before A is ready regardless of B's presence, disabled "Waiting for opponent readiness" after A alone is ready, and disabled "Starting the game" during the go-triggered launch. Timeout and unapproved bypass offer cancel/continue. Rendered start-related lobby/HUD text contains 0 affirmative claims that a connected player is frozen, invisible, invulnerable or protected from injury; the lobby contains R6's exact warning sentence. The same sequence is observable in mock mode with 0 real client launches.

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    mods/duelcore/42.21/media/lua/client/DuelHud.lua, service/announce.py, service/engine.py, tests/test_phase3_p9f26.py, tests/test_phase3_p9f22.py, tests/test_announce.py, tests/test_phase4.py

- Ne modifier aucun autre fichier de production. Si un fichier hors liste doit changer, tu t'arrêtes et tu
  l'écris dans le rapport plutôt que de l'éditer.
- Ne supprimer ni affaiblir un test existant. Seuls les tests nommés dans la « test failure allowlist » de
  `docs/campaigns/phase4/spec.md` peuvent être remplacés, et leur garantie non obsolète doit être conservée.
- Python **stdlib uniquement** : aucune dépendance nouvelle, `tests/test_stdlib_only.py` reste vert.
- Aucun changement de sandbox, d'équilibrage, de packaging, de CI ni de publication Workshop.

## Risques identifiés

Removing an entire server-command handler can break supported announcements sharing its channel; testing only the lobby leaves frozen claims audible in game.

## Vérification

- Gate de l'étape : `/home/chpo/pz-duel/.venv/bin/python -m pytest -q -p no:cacheprovider`
- La **suite complète** doit être verte à la fin de l'étape, pas seulement les tests ajoutés.
- Les critères ci-dessus doivent être prouvés par des tests, pas par une affirmation dans le rapport.

## Commit attendu

`feat(phase4): P11 — Remove client locks and make waiting announcements truthful` (préfixe `fix`/`test`/`docs` si c'est le contenu réel)
