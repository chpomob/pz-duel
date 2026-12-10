---
name: phase5-p13
step: P13
based-on: docs/campaigns/phase5/plan.md
spec: docs/campaigns/phase5/spec.md
---
# P13 — Prove replay compatibility with preserved pre-phase-5 inputs
## Problème
Implement a dedicated opt-in `--capture-phase4-baseline` path in `tests/test_replay.py`, separate from its existing fixture regeneration mode. Reproduce capture with `PYTHONPATH=. python tests/test_replay.py --capture-phase4-baseline --output-dir "$(mktemp -d)"`, using a fresh output directory for each capture. This mode reads the complete tracked baseline tree with `git archive aa8681f883b7e640a14388a164acd2dd0f1d6c5e`, extracts it into a TemporaryDirectory, and launches an isolated Python subprocess with that root as cwd and its root/tests as the import paths. Use the same fixed-object provenance principle as P11; assert that imported engine, state, rules, journal, replay and baseline test helpers resolve inside the extracted tree, never the current checkout. The capture driver uses baseline `tests/test_replay.py::Flow` and `make_table(KILL_RULE)` for valid match metadata, meaningful commands and summary, and the baseline `tests/test_phase4.py::CoordinatorMatch` adapter attached to the same Flow Journal for real engine start records; close its unused initial journal before attaching the shared writer. Inject fixed UTC/monotonic clocks, deterministic UUIDs and synthetic credentials only. Open readiness at elapsed 0, submit A at 10, reconcile timeout at 120, force missing B to issue go, reconcile arrival timeout at 240, execute the baseline arrival continuation, deliver go and observe both connections, then use Flow.start/send/answer/to/close to produce a nonempty replayable game segment. All coordinator facts come from baseline engine operations, and all records share one Journal sequence; do not fabricate start records or splice independently numbered journals. Before publishing, require baseline replay validation to succeed with nonempty command output and both phases' timeout/continuation facts present. Capture the fixture bytes/digest plus baseline `replay_records`, `summarize`, `first_gap` outcomes and normal/--summary CLI exit codes/output for the new journal and every existing replay fixture into literal expected data in `tests/test_replay.py`. Fix tamper/truncation recipes and record their baseline validation/CLI outcomes too. The opt-in mode emits a structured JSON oracle to stdout containing the baseline revision, fixture digests, complete expected command records/summaries, validation results and CLI stdout/stderr/exit codes. Its only file output is the new fixture path under the selected output directory; it must never overwrite existing fixtures or automatically replace expected assertions. Review this baseline-only oracle and copy its values into literal expected data in `tests/test_replay.py` before running current replay comparisons. A second capture into temporary storage must reproduce identical bytes/digest/oracle before accepting them. Default tests compare current replay against the checked-in literal baseline oracle on the unchanged fixture bytes, with no runtime oracle refresh. `service/replay.py`, `MatchCore` and historical journals require no implementation changes.
## Exigences de la spec couvertes
- **R6** — Preserve journal and replay compatibility and atomic lifecycle boundaries. Keep the existing vocabulary and meaning of `ready`, `timeout`, `continue`, `go` and `start_invalidated`, including phase/missing-side data and actual transition order; remove only continuations no longer required by normal expiration. Concurrent reads and duplicate actions cannot duplicate facts, go or launches. Persist real degraded causes in journal and current projection until lifecycle reset, without secrets. Cancellation, invalidation, rematch and shutdown cannot return or apply authority from a replaced lobby, including work delayed by I/O. Previously recorded journals must retain identical replay outputs, commands, summaries and validation results. Do not change `MatchCore` or rewrite historical journals to achieve compatibility.
- **R8** — Deliver regression coverage and consistent English/French operational documentation for this contract. The default suite must pass on Linux and Windows with Python 3.12, 3.13 and 3.14, retaining the existing six CI combinations and build gates. Production remains standard-library-only; default tests use doubles and loopback, with no external network or real game, and preserve explicit real-game integration opt-in. Replace only the obsolete behavioral assertions identified in the allowlist with meaningful new coverage, preserving their unrelated security, race and lifecycle guarantees. Keep archived phase-4 artifacts and recorded hashes unchanged; historical tree-integrity checks must evaluate the frozen historical revision instead of requiring today's production/tests to equal the historical tree. Update the READMEs and both live architecture documents to describe service windows, forcing, guest waiting, recovery, rematch and legacy compatibility consistently; do not claim new real-duel evidence or change `PauseEmpty=true`, in-game announcements or game balance.

## Critères d'acceptation de cette étape
Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :
AC17: compare complete command records, summaries, validation results and CLI exit codes against baseline outputs for the new preserved fixture and all existing replay fixtures. Give the capture mode an `--output-dir` option for temporary regeneration checks; run the documented capture command twice, adding `--output-dir` with distinct `tempfile.TemporaryDirectory` paths supplied by the test harness and compare fixture bytes/digests and parsed stdout oracle values, excluding temporary absolute paths from serialized output. Check imports originate at the fixed baseline and capture has nonempty replay commands; ordinary pytest runs must not regenerate expectations. Retain tampering/truncation/error checks on temporary copies; verify original fixture bytes and historical journals do not change. Run `python -m pytest -q tests/test_replay.py tests/test_journal.py`.

Critères de la spec cités, texte intégral :
- **AC17** — Replay all existing replay fixtures and a preserved pre-phase-5 journal containing readiness/arrival timeouts and continuation facts. Compared with baseline replay, command records, summaries, validation outcomes and exit codes are identical, including tamper/truncation checks; the input journal bytes and `MatchCore` source remain unchanged. Marked invitation tokens and passwords appear 0 times in newly generated coordinator journal records.

## Risques
Computing expected results from the current replay would hide a compatibility regression. A fabricated malformed journal could test only failure rather than compatibility; capture a valid baseline journal with both coordinator phases and meaningful replay output. Never rewrite recorded inputs to accommodate current behavior. A baseline subprocess can silently import current service modules if its path or cwd leaks; verify resolved module origins, fail clearly on missing baseline git history, and keep expectation refresh opt-in and separate from normal tests.

## Dépendances
[P11, P12]

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    tests/test_replay.py, tests/fixtures/phase4_start_coordinator.jsonl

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
