---
name: phase4-p10
step: P10
based-on: docs/campaigns/phase4/plan.md
spec: docs/campaigns/phase4/spec.md
---

# P10 — Cut over the live engine/server hold protocol together

## Problème

In one iteration stop the engine's live hold/release emissions, retries, acknowledgment/result waits and live hold-report handling when removing the server protocol. Remove release-specific probe/countdown vetoes, including `_unreleased_refusal` from `pump`, and open drift baselines at running rather than release. Preserve existing presence, contract/probe checks and disconnect/restart rebasing; P12 adds the final common-go/latch/presence checks and cancellation barriers. This coordinated cutover must not rely on the unverified mod-without-hold fallback or wait for P12 to stop sending removed commands. Delete Lua pre-match hold state, invulnerability/attack-suppression/invisibility setters, movement controls, health/needs/clock restoration, multiplier/simulation-step freeze, persisted hold recovery, hold wire dispatch, capability advertisement, reports and relay. Remove Lua helpers used only by those paths rather than renaming them. Retain normal telemetry/damage observation, mod contract, supported acknowledgments, announcements, `OnServerStarted` capabilities and `OnTickEvenPaused` communication. Replace contradictory Lua and live-engine assertions/sequence offsets in this same change with removal and positive communications regressions. Preserve shared harness imports until their remaining consumers migrate. Inactive engine definitions are removed in P12; keep the pure held-player formatter definitions and their shared `HOLD_CALLS` constant until P13 migrates the UI tests that still call them. Use a supported non-hold command in the sequence-isolation test. F1–F5 are addressed by deleting the ineffective protection, not granting cheats or adding a replacement shield; preserve F7's working empty-server startup.

## Exigences de la spec couvertes

- **R5** — Remove the mod's pre-match hold behavior entirely: invulnerability, zombie-attack suppression, invisibility, movement locking, needs/health or world-time restoration, multiplier/simulation-step freezing, the client hold channel and its stale-lock handling. Stop advertising hold capability and remove the referee's hold_time/release_time emission, result waiting, retries and live hold reporting. Remove helpers whose only purpose was that protocol. Keep `PauseEmpty=true`, empty-server capability publication and paused-tick communications operational. Preserve legitimate drift suspension/rebasing during disconnects and server restarts; begin the new match's drift baseline at running without depending on a release command. Retain a truthful in-game waiting display and existing announcement behavior without asserting that a connected player is frozen or protected.
- **R7** — Add regression coverage for the new start and replace only assertions that intentionally contradict R1–R6, retaining equivalent unrelated protection for security, replay, contract/probe checks, announcements and platform launch behavior. The service must remain standard-library-only. The default test run must reject accidental non-loopback network access, including readiness/go attempts, while permitting loopback doubles; real-game integration remains explicit opt-in. Deliver a passing full default suite on Python 3.12, 3.13 and 3.14 on Linux and Windows, and preserve the existing build and release workflow checks without broadening their scope.

## Critères d'acceptation de cette étape

Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :

AC12–AC13: execute shipped Lua through the existing harness with zero ordinary ticks/players, observe startup caps and processing/acknowledgment of a supported command on paused ticks. Inspect executable Lua for zero hold setters/restore operations/handlers/capabilities/reports, and exercise a waiting player while observing zero protection/time-control calls. Run complete normal and host-approved degraded `RealMatch` flows against the no-hold mod/double now, with readiness/go prepared: zero hold/release commands or waits, supported probes acknowledged, countdown completes, and drift opens at running without release acknowledgments. Preserve telemetry, replay and command/announcement sequencing checks. Run unchanged replay/clock suites; do not defer failures caused by this cutover to P12.

Critères de la spec cités, texte intégral :

- **AC12** (R5) — A regression check of the shipped server/client Lua finds 0 pre-match hold setters, multiplier/clock/health/needs freeze or restoration operations, hold handlers or movement-lock callbacks. A complete normal and degraded match emits 0 hold_time/release_time commands, hold capability claims or live hold-applied/leaked reports. Assertions inspect executable behavior/source rather than accepting a renamed hold mechanism.
- **AC13** (R5) — With 0 online players and no ordinary OnTick, server startup publishes capabilities and paused-tick communications still process a supported non-hold command. Generated server configuration retains `PauseEmpty=true`. Existing disconnect grace, restart drift/rebasing, replay, match announcements and countdown coverage passes without release acknowledgments; a pre-running age difference does not enter the new running drift baseline. The HUD can show waiting while making 0 movement/protection/time-control calls.

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    service/engine.py, mods/duelcore/42.21/media/lua/server/DuelCore.lua, tests/test_match.py, tests/test_phase3_p9f21.py, tests/test_phase3_p9f26.py, tests/test_phase3_p9f22.py, tests/test_phase4.py

- Ne modifier aucun autre fichier de production. Si un fichier hors liste doit changer, tu t'arrêtes et tu
  l'écris dans le rapport plutôt que de l'éditer.
- Ne supprimer ni affaiblir un test existant. Seuls les tests nommés dans la « test failure allowlist » de
  `docs/campaigns/phase4/spec.md` peuvent être remplacés, et leur garantie non obsolète doit être conservée.
- Python **stdlib uniquement** : aucune dépendance nouvelle, `tests/test_stdlib_only.py` reste vert.
- Aucun changement de sandbox, d'équilibrage, de packaging, de CI ni de publication Workshop.

## Leçon de la tentative précédente (30/11/2026)

Un premier passage a été coupé par le quota Codex (`You've hit your usage limit`) après 31 min de
BUILD : ce n'était pas un défaut de code. Le diff partiel est conservé dans
`docs/campaigns/phase4/steps/P10-attempt1.patch` — **base de lecture uniquement**, ne l'applique pas
aveuglément : la bascule arbitre↔mod doit rester atomique dans cette étape. Rappel : aucun test ne doit
bloquer, la suite complète doit être verte en moins de 25 minutes, et rien hors périmètre ne doit être
touché.

## Risques identifiés

Hold code shares tick and command plumbing with legitimate operations; deleting whole listeners can reintroduce the empty-server contract deadlock; source-name checks alone could accept renamed protection behavior; removing Lua ahead of its engine consumer strands the match in a release wait, so both must change together.

## Suivi de revue distinct : coordination des actions mock

Les constats A1–A3 de `../loop-out/P10/phase4/02_review_1.json` concernent une
correction de concurrence des actions P9, distincte de la suppression hold/release.
Son périmètre, ses tests et ses risques sont décrits dans l'entrée « P10 review
follow-up: Coordinate mock actions with countdown » du plan.

Supprimer les verrous moteur externes autour de `submit_ready` : l'ordre reste
`_ready_lock` puis `self.lock`, et les écritures de journal restent hors du verrou
moteur. Enregistrer les actions mock en cours par lobby, avec retrait en `finally`;
le pump observe ces enregistrements et ouvre le décompte dans une même section
critique. Un `Condition.wait` libère entièrement le RLock, sans supprimer cet
enregistrement. Couvrir un écrivain déjà actif, les lectures et continuations
concurrentes, les refus et le remplacement du lobby.

## Vérification

- Gate de l'étape : `/home/chpo/pz-duel/.venv/bin/python -m pytest -q -p no:cacheprovider`
- La **suite complète** doit être verte à la fin de l'étape, pas seulement les tests ajoutés.
- Les critères ci-dessus doivent être prouvés par des tests, pas par une affirmation dans le rapport.

## Commit attendu

`feat(phase4): P10 — Cut over the live engine/server hold protocol together` (préfixe `fix`/`test`/`docs` si c'est le contenu réel)
