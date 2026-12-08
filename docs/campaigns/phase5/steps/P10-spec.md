---
name: phase5-p10
step: P10
based-on: docs/campaigns/phase5/plan.md
spec: docs/campaigns/phase5/spec.md
---
# P10 — Bound the complete guest attempt by elapsed time and saved cadence
## Problème
Start a monotonic Stopwatch immediately before readiness submission, after local preparation and optional verification. Make `Wait-Go` use one saved `guest_wait_s` budget covering POST, GETs, response bodies, validation and intervening waits. The first status GET follows a successfully validated readiness response immediately if budget remains; later GETs begin no sooner than the saved polling interval after the preceding response completes. Check remaining elapsed budget before each wait/request, after responses and validation, and immediately before consuming authorization to start the client. Include the immediate first GET even if the readiness response already reports go, keeping both operations selected and current. Bound every request by min(saved request timeout, remaining budget), including headers/body, and never schedule request/spawn at the limit. Expired-but-valid pending replies keep waiting; service remaining time, poll/request suggestions, poll counts and wall-clock changes cannot enlarge or shorten the saved attempt into a service cutoff. Carry the attempt clock through the native launch decision, but do not attempt to govern an already launched process. Replace latch/reopen output with “Waiting for the host” and distinct local-limit/transient-current-file retry versus unavailable-invitation/new-file recovery. Preserve mod staging, cleanup, Ctrl+C and failure restoration.
## Exigences de la spec couvertes
- **R4** — A newly generated guest launcher waits independently of the service's informative windows. Add `guest_wait_s` to `runtime.json`, default 900 seconds when absent, accepting finite numeric values strictly greater than 0 and at most 3600 seconds, including fractional seconds, and rejecting booleans and nonnumeric values in both loaded and injected configuration. Save this budget in the generated invitation context. The single attempt's elapsed-time budget starts immediately before readiness submission, after successful local preparation and any optional code verification, and covers the POST, status requests and intervening waits. Neither service `remaining_s`, response timing, polling count nor guest wall-clock changes may extend it. The first status GET follows a successful readiness response immediately if budget remains; each subsequent GET waits at least the saved polling interval after the preceding status response. Every request is bounded by both the saved request timeout and the remaining attempt budget. Continue through valid expired-but-pending replies; launch once only on current valid authorization received before the local limit. On limit exhaustion, network/HTTP/validation failure, cancellation or replacement, do not launch; report a clear reason and distinguish retrying the current file from requesting a new file. Preserve existing local installation, failure recovery, optional-code and secret-redaction guarantees.
- **R5** — Expose the exact public and guest status contract below. The new launcher explicitly requests contract 2 on both readiness and status operations; callers omitting selection receive the legacy shape. Preserve legacy fast-path usability and fail-closed behavior while the active window is expired or invitation authority is invalid. Legacy expiration is assessed against the currently active phase, not retained as an invitation-wide failure: a late automatic go opens a fresh arrival window, within which a still-polling or retried old file may launch on valid authority. A terminated old launcher invocation is not resumed automatically. New launchers accept valid arrival authorization with service `remaining_s = 0`, and reject inconsistent identity, shape, types and authority. Contract selection grants no extra authority: invitation token, side, lobby, route, HTTP method/body limits and cancellation/replacement checks remain mandatory. A rematch refreshes invitation authority, generated file and optional verification code as today; old lobby files cannot authorize a launch for the replacement lobby.

## Critères d'acceptation de cette étape
Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :
AC9–AC11: instrument only elapsed-clock/sleep dependencies in the existing execution harness, with observable clock probes; do not replace `Wait-Go`, validators or HTTP. Test 900-second budget succeeding at simulated 130 and expired arrival remaining 0 in both code modes. With instantaneous responses and budget .2/poll .05 assert POST once, GET at 0/.05/.10/.15 and none/spawn at .20; nonzero response duration cannot add GETs. Exercise suggestions 1e-10/1e10, ±3600 wall shifts, stalled initial POST, stalled GET headers/body, authorization completing exactly at limit, and elapsed limit crossed just before spawn. Check request bounds, refusal, 403/410/503, malformed JSON, cancellation/rematch guidance, no secret output, wrong-code zero requests and preserved installed mod on failure/interruption. Replace only allowlisted old countdown/poll-count/service-shortened bound assertions.

Critères de la spec cités, texte intégral :
- **AC9** — Execute the real newly generated embedded launcher with and without optional code verification against a controlled loopback service: return readiness pending before and after the informative deadline, then valid go while service arrival remaining time is 0 and local guest time remains. The same invocation succeeds, submits readiness once, polls through expiration, starts exactly 1 client with the expected join arguments, and prints “Waiting for the host” without an instruction to continue in degraded mode or reopen solely because of service expiration. A configured 900-second attempt can still succeed at elapsed second 130, using controlled timing rather than a real 130-second test sleep.
- **AC10** — With a controlled launcher elapsed clock, a pending-only attempt with `guest_wait_s = 0.2` schedules no request or launch at or after 0.2 seconds and bounds any in-flight headers/body wait by the remaining budget. Apply the same limit to an initial stalled readiness POST and an authorized response completing at the limit: both yield 0 launches. With instantaneous POST/GET responses and saved polling interval 0.05 seconds, the first GET is at elapsed 0 immediately after the POST response and subsequent GETs are at 0.05, 0.10 and 0.15 seconds, with none at 0.20; nonzero request duration can only reduce the maximum of 4 GETs. Response intervals of 1e-10 or 1e10 cannot increase this rate or extend the budget. A 3600-second shift of the guest wall clock does not affect the result. Failure reports the independent guest wait limit and retry guidance, rather than a service latch.
- **AC11** — For each of readiness POST and status GET, network refusal, stalled headers/body, HTTP 403/410/503, malformed JSON and stale lobby identity produce 0 launches and preserve existing mod recovery guarantees. Cancellation/replacement reports that the invitation is unavailable and requests the new file and optional code; a local attempt limit or transient network failure advises contacting the host and retrying the current-lobby file. An incorrect optional verification code produces 0 readiness calls and 0 launches.

## Risques
Restarting the timer after POST or sleeping before the first GET violates the total budget. Whole-second rounding and platform timeout granularity can extend fractional budgets; every completion needs an elapsed recheck. Testing Python simulation instead of the generated script would not verify production. If timing dependencies are instrumented, assertions must prove the real loop uses them.

## Dépendances
[P9]

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    service/guest_launcher.py, tests/doubles/launcher_check.py, tests/test_guest_launcher.py

- Ne modifier aucun autre fichier. Si un fichier hors liste doit changer, tu t'arrêtes et tu l'écris
  dans le rapport plutôt que de l'éditer.
- Ne supprimer ni affaiblir un test existant. Seuls les sélecteurs listés dans la « Test failure
  allowlist » de `docs/campaigns/phase5/spec.md` peuvent être remplacés, par la garantie de
  remplacement décrite dans la table d'appropriation (`docs/campaigns/phase5/plan.md`).
- **`MatchCore` ne change pas** : aucun fichier de `service/rules.py` hors la validation
  `guest_wait_s` de P1, aucun changement de protocole de jeu, d'intégration ou de rejeu.
- Python **stdlib uniquement** : aucune dépendance nouvelle, `tests/test_stdlib_only.py` reste vert.
- Aucune connexion réseau réelle dans la suite par défaut ; les doubles et la boucle locale suffisent.
- Les documents bilingues se mettent à jour dans les deux langues, sans affirmer qu'un joueur
  connecté est figé, invisible, invulnérable ou protégé.
- Avant de rendre : suite complète `/home/chpo/pz-duel/.venv/bin/python -m pytest -q` verte, ou l'échec nommé dans le rapport.

## Rappel de campagne

- Spec : `docs/campaigns/phase5/spec.md` (amendement A1 inclus). Plan : `docs/campaigns/phase5/plan.md`.
- L'étape est approuvée par la revue adversariale ; un APPROVE ne remplace pas la suite complète.
- Journal de campagne : `docs/campaigns/phase5/campaign.log`.
