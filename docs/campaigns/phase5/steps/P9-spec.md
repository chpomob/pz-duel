---
name: phase5-p9
step: P9
based-on: docs/campaigns/phase5/plan.md
spec: docs/campaigns/phase5/spec.md
---
# P9 — Enforce contract-2 response validation in the real generated launcher
## Problème
Send `X-PZDuel-Start-Contract: 2` on both POST and GET. Extend `Assert-StartStatus`/`Assert-StartReason` to require the exact 19 keys, strict JSON framing/duplicate rejection and response-size bound. Validate identity, lowercase hex IDs, actual bool versus numeric types, finite values, active/null timing, valid phases, false compatibility latch, expiration/zero consistency, ordered distinct sides, exact pending bypass shape, valid persistent causes and degradation consistency. Preserve historical arrival continuation causes as valid cause data, without accepting a pending timeout decision. Require usable guest wait states and explicit readiness after POST; reject new-launch authority outside current arrival, missing or concealed go contradictions and pending approvals. Accept coherent expired arrival authorization with zero remaining time; treat `timeout_missing` as historical phase data rather than live missing sides. Keep public versus side semantics separate where the side response cannot reveal the other side's flags. Give a missing new key explicit file/service compatibility guidance. Build independent legacy and contract-2 response fixtures and record request headers in `StartService`; fixtures must not call production serializers. P9 also owns `test_p7_context_is_inert_complete_and_independent_of_generation_time`: replace only its blanket `b"deadline" not in first.lower()` assertion with checks allowing the `deadline_expired` validator field while forbidding a generated/context deadline computed from generation time or a comparison of the service UTC deadline with guest wall time. Preserve identical bytes under changed generation clocks, inert/exact context, encoded token/URL secrecy, code digest, both code modes and size/line bounds. Exercise the real validator with a valid `deadline_expired` reply; controlled wall-clock-shift execution in P10 supplements these checks.
## Exigences de la spec couvertes
- **R1** — Service deadlines are informative. Keep `go_timeout_s` (default 120 seconds) as the readiness window measured from playable-lobby opening and the independent arrival window measured from the unique go. Reconcile expiration before admitting late readiness, presence or host decisions; publish expiration and journal one `timeout` fact per expired active phase, with the phase and sides missing from the already admitted state. Expiration does not set a blocking latch, create a pending host decision, mark a start degraded, renew a window, or revoke otherwise valid authorization. Wall-clock changes cannot change elapsed-time behavior or the published UTC deadline of an already active window. A completed or invalidated phase has no active deadline; reconnecting during countdown does not open a new arrival window or reauthorize an already completed launch path.
- **R4** — A newly generated guest launcher waits independently of the service's informative windows. Add `guest_wait_s` to `runtime.json`, default 900 seconds when absent, accepting finite numeric values strictly greater than 0 and at most 3600 seconds, including fractional seconds, and rejecting booleans and nonnumeric values in both loaded and injected configuration. Save this budget in the generated invitation context. The single attempt's elapsed-time budget starts immediately before readiness submission, after successful local preparation and any optional code verification, and covers the POST, status requests and intervening waits. Neither service `remaining_s`, response timing, polling count nor guest wall-clock changes may extend it. The first status GET follows a successful readiness response immediately if budget remains; each subsequent GET waits at least the saved polling interval after the preceding status response. Every request is bounded by both the saved request timeout and the remaining attempt budget. Continue through valid expired-but-pending replies; launch once only on current valid authorization received before the local limit. On limit exhaustion, network/HTTP/validation failure, cancellation or replacement, do not launch; report a clear reason and distinguish retrying the current file from requesting a new file. Preserve existing local installation, failure recovery, optional-code and secret-redaction guarantees.
- **R5** — Expose the exact public and guest status contract below. The new launcher explicitly requests contract 2 on both readiness and status operations; callers omitting selection receive the legacy shape. Preserve legacy fast-path usability and fail-closed behavior while the active window is expired or invitation authority is invalid. Legacy expiration is assessed against the currently active phase, not retained as an invitation-wide failure: a late automatic go opens a fresh arrival window, within which a still-polling or retried old file may launch on valid authority. A terminated old launcher invocation is not resumed automatically. New launchers accept valid arrival authorization with service `remaining_s = 0`, and reject inconsistent identity, shape, types and authority. Contract selection grants no extra authority: invitation token, side, lobby, route, HTTP method/body limits and cancellation/replacement checks remain mandatory. A rematch refreshes invitation authority, generated file and optional verification code as today; old lobby files cannot authorize a launch for the replacement lobby.

## Critères d'acceptation de cette étape
Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :
AC11/AC12/AC14: execute the embedded validator against missing, extra and duplicate keys, bool-as-number, null/string/nonfinite numerics, wrong identity, malformed go, unknown phases/causes, duplicate/unordered sides, inconsistent degradation, timing, expiration and authority. Each invalid response in either POST or GET yields zero launches; valid zero-remaining arrival authorizes once. Assert header selection on both requests, no call for an incorrect optional code and failure against an old-service 18-key reply. In `test_p8_bad_response_never_launches`, replace only the obsolete `remaining_s = 0` invalid fixture; retain every actually malformed case. Also migrate the specifically allowlisted word ban in `test_p7_context_is_inert_complete_and_independent_of_generation_time` as described above, and run both named tests in both code modes; the valid expired-arrival case must launch once rather than fail on the word `deadline`. Keep `deadline` as data, never a comparison with the guest wall clock.

Critères de la spec cités, texte intégral :
- **AC11** — For each of readiness POST and status GET, network refusal, stalled headers/body, HTTP 403/410/503, malformed JSON and stale lobby identity produce 0 launches and preserve existing mod recovery guarantees. Cancellation/replacement reports that the invitation is unavailable and requests the new file and optional code; a local attempt limit or transient network failure advises contacting the host and retrying the current-lobby file. An incorrect optional verification code produces 0 readiness calls and 0 launches.
- **AC12** — For each live side-specific ready/status operation, contract 2 returns exactly the 19 keys below with the stated types and relationships; the public start view uses side maps and adds no secrets. Missing, unknown and duplicate JSON keys, booleans masquerading as numbers, NaN/infinity, unknown phases, invalid causes, changed identity and contradictory go/authorization/expiration combinations are rejected before launch. A valid expired arrival response can carry authorization and the same 32-character hexadecimal go at `remaining_s = 0`.
- **AC14** — Contract selection is absent or exactly one `X-PZDuel-Start-Contract: 2` request header; duplicates or any other value receive HTTP 400 `invalid_contract` without readiness mutation. Selection does not weaken existing strict route, verb, token, body, side/lobby, peer-cap or request-timeout tests. A rematch changes lobby authority and generated file bytes, refreshes the optional code from those bytes, and rejects an old file even when game credentials are retained.

## Risques
An exact field count without exact names admits substitutions. PowerShell coercion can accept booleans as numbers or scalars as arrays. Applying the old `timeout_missing`/latch invariant rejects valid informative expiration; checking it against live sides loses snapshot semantics.

## Dépendances
[P8]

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
