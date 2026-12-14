"""Phase-4 archives and documentation contracts, formerly embedded in real-duel.md.

Paths in manifests and digest inputs use POSIX spelling on every platform. The report's
caller enumeration is historical evidence, not a constraint on future production callers.
"""

from __future__ import annotations

import ast
import hashlib
import json
import posixpath
import re
import subprocess
from pathlib import Path, PurePosixPath

import pytest

ROOT = Path(__file__).resolve().parents[1]
CAMPAIGN = ROOT / "docs/campaigns/phase4"


def normalized_path(path: str) -> str:
    return posixpath.normpath(PurePosixPath(path.replace("\\", "/")).as_posix())


def git_paths(*args: str) -> list[str]:
    paths = subprocess.check_output(["git", *args], cwd=ROOT, encoding="utf-8").splitlines()
    return sorted(normalized_path(path) for path in paths)


def git_blob(revision: str, path: str) -> bytes:
    result = subprocess.run(
        ["git", "show", f"{revision}:{path}"], cwd=ROOT, capture_output=True,
    )
    if result.returncode:
        pytest.fail(f"Historical Git blob unavailable: {revision}:{path}")
    return result.stdout


@pytest.mark.parametrize("path", ["tests/test_share.py", r"tests\test_share.py"])
def test_archive_paths_have_the_same_spelling_on_every_platform(path):
    assert normalized_path(path) == "tests/test_share.py"


def test_ac17_documented_flow_matches_ui_api_and_launchers():
    root = ROOT
    paths = ('README.md', 'README.fr.md', 'docs/design/en/02-two-server-architecture.md', 'docs/design/fr/02-archi-deux-serveurs.md')
    docs = {p: ' '.join((root / p).read_text(encoding='utf-8').split()) for p in paths}
    runtime = json.loads((root / 'service/runtime.json').read_text(encoding='utf-8'))
    sources = {p: (root / p).read_text(encoding='utf-8') for p in ('service/engine.py', 'service/guest_launcher.py', 'service/share.py', 'ui/app.js')}
    shared = ('Ready', 'Waiting for opponent readiness', 'Starting the game', 'Continue in degraded mode', 'Cancel start', 'no_local_player', 'POST /api/action', '`ready`', '`open_game`', '`continue_start`', '`cancel`', 'POST /<token>/ready', 'GET /<token>/start', '/api/state', 'PauseEmpty=true', '+connect', 'SHA-256', 'phase-4', 'legacy')
    for path, doc in docs.items():
        for text in shared:
            assert text in doc, (path, text)
    for label in ('Ready', 'Waiting for opponent readiness', 'Starting the game', 'Continue in degraded mode', 'Cancel start'):
        assert label in sources['ui/app.js'], label
    for action in ('ready', 'open_game', 'continue_start', 'cancel'):
        assert f'"{action}"' in sources['service/engine.py'], action
    assert 'function Wait-Go' in sources['service/guest_launcher.py'] and 'POWERSHELL_DIRECT' in sources['service/guest_launcher.py']


def test_ac17_both_languages_cover_recovery_and_renewal():
    root = ROOT
    paths = ('README.md', 'README.fr.md', 'docs/design/en/02-two-server-architecture.md', 'docs/design/fr/02-archi-deux-serveurs.md')
    docs = {p: ' '.join((root / p).read_text(encoding='utf-8').split()) for p in paths}
    cases = (
        ('both players are currently observed connected', 'deux joueurs sont actuellement observés connectés'),
        ('before entering running', 'avant de passer en running'),
        ('with and without code verification', 'avec et sans vérification du code'),
        ('late readiness', 'préparation tardive'),
        ('original readiness deadline', 'échéance initiale de préparation'),
        ('another host decision', 'nouvelle décision de l’hôte'),
        ('same current-lobby file', 'même fichier du lobby courant'),
        ('network failure', 'erreur réseau'),
        ('does not recall', 'ne rappelle pas'),
        ('retained game credentials', 'identifiants de jeu conservés'),
        ('new file and optional code', 'nouveau fichier et le code optionnel'),
        ('no injury protection', 'aucune protection contre les blessures'),
        ('late readiness automatically permits the unique go', 'la préparation tardive permet automatiquement le go unique'),
        ('stays degraded even if everyone became ready late', 'reste dégradé même si tout le monde est devenu prêt entre-temps'),
        ('arrival continuation is unavailable and cannot renew the window', "la continuation d'arrivée est indisponible et ne peut pas renouveler la fenêtre"),
        ('never issues another go or repeats a service-managed client launch', "n'émet jamais un autre go et ne répète aucun lancement de client géré par le service"),
        ('implicitly ready only while connected', 'implicitement prêt que pendant sa connexion'),
        ('even with two explicit readiness signals', 'même avec deux préparations explicites'),
        ('any pending bypass still needs its own approval', 'tout contournement en attente exige encore son approbation propre'),
        ('without a new go or renewed arrival interval', "sans nouveau go ni renouvellement de l'intervalle d'arrivée"),
        ('cannot make loading times identical', 'sans rendre leurs temps de chargement identiques'),
        ('Opening a launcher later does not start a new readiness budget', 'Ouvrir le lanceur plus tard ne redonne pas un délai de préparation entier'),
        ('Old phase-4 files refuse the ended lobby', 'Les anciens fichiers phase-4 refusent le lobby terminé'),
        ('Only legacy files/manual joins can reuse', 'Seuls les fichiers legacy ou les connexions manuelles réutilisent'),
    )
    for path, doc in docs.items():
        lang = int(path == 'README.fr.md' or '/fr/' in path)
        for pair in cases:
            assert pair[lang] in doc, (path, pair[lang])


def test_p16_bilingual_informative_windows_guest_budget_and_legacy_contract():
    runtime = json.loads((ROOT / 'service/runtime.json').read_text(encoding='utf-8'))
    assert runtime['guest_wait_s'] == 900
    cases = (
        ('two independent 120-second informative windows', 'deux fenêtres informatives indépendantes de 120 secondes'),
        ('arrival from the unique go', "arrivée depuis le go unique"),
        ('go at 150 seconds opens arrival until 270 seconds', "un go à 150 secondes ouvre l'arrivée jusqu'à 270 secondes"),
        ('expiration alone is not degradation', "l'expiration seule ne rend pas le départ dégradé"),
        ('no host decision is required for normal late progress', "aucune décision de l'hôte n'est requise pour une progression tardive normale"),
        ('force only missing readiness in the current lobby after its deadline', 'forcer uniquement la préparation manquante du lobby courant après son échéance'),
        ('without fabricating explicit readiness', 'sans fabriquer de préparation explicite'),
        ('approve each pre-go bypass separately before any readiness force', 'approuver séparément chaque contournement avant go, avant tout forçage de préparation'),
        ('post-go bypass is recorded without approval', 'le contournement après go est consigné sans approbation'),
        ('a connection after actual go delivery is not a new bypass', "une connexion après remise effective du go n'est pas un nouveau contournement"),
        ('Readiness POST and status GET responses can both deliver go', 'Les réponses au POST de préparation et au GET de statut peuvent toutes deux remettre le go'),
        ('counts as actual delivery for bypass detection, including the readiness POST that issues go', 'compte comme remise effective pour la détection des contournements, y compris le POST de préparation qui émet le go'),
        ('Phase-5 launchers ignore go in the POST response and require a confirming status GET before launching', 'Les lanceurs phase-5 ignorent le go dans la réponse au POST et exigent un GET de statut de confirmation avant de lancer'),
        ('older phase-4 launchers and API callers can act on the POST authorization', "les anciens lanceurs phase-4 et les appels API peuvent utiliser l'autorisation du POST"),
        ('no pending decision, including after arrival expiration', "aucune décision en attente, même après expiration de l'arrivée"),
        ('cannot authorize a duplicate local launch', 'ne peut pas autoriser un lancement local en double'),
        ('`guest_wait_s` = `900 s`', '`guest_wait_s` = `900 s`'),
        ('maximum `3600 s`', 'maximum `3600 s`'),
        ('finite numbers with `0 < guest_wait_s <= 3600`, including fractional seconds', 'nombres finis avec `0 < guest_wait_s <= 3600`, y compris les secondes fractionnaires'),
        ('booleans and nonnumeric values are rejected', 'les booléens et valeurs non numériques sont refusés'),
        ('saved in the generated invitation', "enregistrés dans l'invitation générée"),
        ('starts immediately before readiness submission', "commence juste avant l'envoi de la préparation"),
        ('covers the POST, status requests and intervening waits', "couvre le POST, les requêtes de statut et les attentes intermédiaires"),
        ('first status GET is immediate', 'premier GET de statut est immédiat'),
        ('after the preceding status response', 'après la réponse de statut précédente'),
        ('bounded by the saved request timeout and remaining attempt budget', "bornée par le délai de requête enregistré et le budget restant de la tentative"),
        ('service timing, response timing, polling count and wall-clock changes cannot extend', "temps du service, durée des réponses, nombre de requêtes et changements d'horloge civile ne peuvent pas prolonger"),
        ('valid expired-but-pending replies', 'réponses valides expirées mais en attente'),
        ('`X-PZDuel-Start-Contract: 2` on both readiness and status', '`X-PZDuel-Start-Contract: 2` pour la préparation et le statut'),
        ('`remaining_s = 0` can authorize arrival', "`remaining_s = 0` peut autoriser l'arrivée"),
        ('omitting selection receives the legacy 18-key shape', 'sans sélection reçoit la forme legacy à 18 clés'),
        ('old phase-4 files retain the fast path', 'les anciens fichiers phase-4 gardent le parcours rapide'),
        ('refuse an expired active window', 'refusent une fenêtre active expirée'),
        ('fresh arrival window after late go', "nouvelle fenêtre d'arrivée après un go tardif"),
        ('still-polling or retried old file', 'ancien fichier encore en attente ou relancé'),
        ('an exited invocation is never resumed automatically', "une invocation terminée ne reprend jamais automatiquement"),
        ('pre-phase-5 files do not support the extended guest wait', "les fichiers antérieurs à la phase-5 ne prennent pas en charge l'attente invitée prolongée"),
        ('Force readiness', 'Force readiness'),
        ('Approve bypass for side A', 'Approve bypass for side A'),
        ('Still waiting', 'Still waiting'),
        ('No new real-duel evidence is claimed for phase-5', "Aucune nouvelle preuve de duel réel n'est revendiquée pour la phase-5"),
    )
    paths = ('README.md', 'README.fr.md', 'docs/design/en/02-two-server-architecture.md', 'docs/design/fr/02-archi-deux-serveurs.md')
    for path in paths:
        doc = ' '.join((ROOT / path).read_text(encoding='utf-8').split())
        lang = int(path == 'README.fr.md' or '/fr/' in path)
        for pair in cases:
            assert pair[lang] in doc, (path, pair[lang])


@pytest.mark.parametrize('phase, expired, bypass_side, click, label, action', [
    ('readiness', False, None, 'open-game', 'Ready', 'ready'),
    ('readiness', True, None, 'continue-start', 'Force readiness', 'continue_start'),
    ('readiness', False, 'A', 'continue-start', 'Approve bypass for side A', 'continue_start'),
    ('readiness', False, 'B', 'continue-start', 'Approve bypass for side B', 'continue_start'),
    ('arrival', False, None, 'cancel', 'Cancel start', 'cancel'),
    ('arrival', True, None, 'cancel', 'Still waiting', 'cancel'),
])
def test_p16_documented_controls_match_rendered_labels_and_action_routes(
    phase, expired, bypass_side, click, label, action,
):
    from service.state import StartView
    from test_phase3_p9f21 import run_lobby_ui

    start = StartView(phase=phase, lobby_id='test-lobby', deadline_expired=expired,
                      remaining_s=0 if expired else 1).to_dict()
    if bypass_side:
        start['pending_decision'] = {'cause': 'legacy_bypass', 'side': bypass_side}
    if phase == 'arrival':
        start['go'] = 'current-go'
    [result] = run_lobby_ui([{'start': start}], [click])
    assert label in result['html']
    assert '>Cancel start</button>' in result['html']
    assert 'Once a player connects, their world runs and can injure them before countdown.' in result['html']
    if phase == 'arrival':
        assert 'data-action="continue-start"' not in result['html']
    else:
        assert ('data-action="continue-start"' in result['html']) is (expired or bypass_side is not None)
    body = {'action': action, 'lobby_id': 'test-lobby'}
    if action == 'continue_start':
        body['decision'] = start['pending_decision'] or {
            'cause': 'timeout_continuation', 'missing': ['A', 'B']}
    assert result['requests'] == [{'path': '/api/action', 'body': body}]
    control = '`Cancel start`' if click == 'cancel' else f'`{label}`'
    if click == 'continue-start':
        control += ' / `Continue in degraded mode`'
    for path in ('README.md', 'README.fr.md', 'docs/design/en/02-two-server-architecture.md', 'docs/design/fr/02-archi-deux-serveurs.md'):
        doc = (ROOT / path).read_text(encoding='utf-8')
        rows = [
            [cell.strip() for cell in line.strip().strip('|').split('|')]
            for line in doc.splitlines() if line.strip().startswith('|')
        ]
        assert [control, '`POST /api/action`', f'`{action}`'] in rows, (path, control, action)


def test_ac17_documented_durations_and_empty_server_pause():
    root = ROOT
    paths = ('README.md', 'README.fr.md', 'docs/design/en/02-two-server-architecture.md', 'docs/design/fr/02-archi-deux-serveurs.md')
    docs = {p: ' '.join((root / p).read_text(encoding='utf-8').split()) for p in paths}
    runtime = json.loads((root / 'service/runtime.json').read_text(encoding='utf-8'))
    assert {key: runtime[key] for key in ('go_timeout_s', 'go_poll_s', 'go_request_timeout_s', 'countdown_s')} == {'go_timeout_s': 120, 'go_poll_s': 1, 'go_request_timeout_s': 5, 'countdown_s': 3}
    for path, doc in docs.items():
        for key in ('go_timeout_s', 'go_poll_s', 'go_request_timeout_s', 'countdown_s'):
            assert f'`{key}` = `{runtime[key]} s`' in doc, (path, key)
    assert runtime['managed_ini']['PauseEmpty'] == 'true'


def test_ac17_no_superseded_documentation_claims():
    root = ROOT
    paths = ('README.md', 'README.fr.md', 'docs/design/en/02-two-server-architecture.md', 'docs/design/fr/02-archi-deux-serveurs.md')
    docs = {p: ' '.join((root / p).read_text(encoding='utf-8').split()) for p in paths}
    stale = (r'Waiting for your opponent…', r'Open the game`', r'Starting the duel…', r'PauseEmpty=false', r'guest can simply run the same', r'invité peut simplement relancer le même', r'Typing the previous password.*keeps the old', r"Saisir l[’']ancien mot de passe.*garde l[’']ancien", r'(?:connected players?|first arrivals?) (?:is|are|remains?) (?:frozen|invisible|invulnerable|protected)', r'joueurs? connectés? (?:est|sont|restent?) (?:figés?|invisibles?|invulnérables?|protégés?)')
    for path, doc in docs.items():
        for pattern in stale:
            assert not re.search(pattern, doc.replace('**', ''), re.I), (path, pattern)


def test_archive_hashes_identity_and_evidence_status():
    root = ROOT
    campaign = root / 'docs/campaigns/phase4'
    hashes = {'BRIEF.md': '260c0a4902e1e77020d95bbebe8e444cfb497a97d7f21efb82bbe3c8157aa15f', 'findings.json': '73eb152ccd5741a97e2dfc4bbf2f3fd59d84f9e66bdfaf2a971bfe34498a099d', 'spec.md': 'b092d4cabe7240acdb4fd619553e51a3dc9d71c45b3bfcba7b811297e1ea0647', 'plan.md': '4e4fca414a51a4c8e9f8821249e7a551621170051ff72a8a3c57ee2663fd1400'}
    for name, digest in hashes.items():
        assert hashlib.sha256((campaign / name).read_bytes()).hexdigest() == digest, name
    spec, plan = ((campaign / name).read_text(encoding='utf-8') for name in ('spec.md', 'plan.md'))
    assert 'name: "phase4-out-of-world-start"' in spec and 'spec: "phase4-out-of-world-start"' in plan
    assert 'version: "1.0"' in spec and 'version: "1.0"' in plan
    assert re.findall(r'^### P(\d+):', plan, re.M) == [str(n) for n in range(1, 20)]
    assert re.findall(r'^- R(\d+):', spec, re.M) == [str(n) for n in range(1, 9)]
    assert re.findall(r'^- AC(\d+) \(R\d+\):', spec, re.M) == [str(n) for n in range(1, 19)]
    report = (campaign / 'real-duel.md').read_text(encoding='utf-8').split('<!-- AC17-AUDIT -->', 1)[0] if (campaign / 'real-duel.md').exists() else ''
    assert 'AC18: INCOMPLETE' in report and 'Actual attempts executed: 0 / 3' in report
    assert all(label in report for label in ('R8', 'AC17', 'P16', 'P18', 'Attempt 1', 'Attempt 2', 'Attempt 3', 'health/damage', 'operator review', 'No verification-only sandbox/balance or protection changes'))


def test_p21_reviewed_tree_integrity_and_scope():
    root = ROOT
    report = (root / 'docs/campaigns/phase4/real-duel.md').read_text(encoding='utf-8')
    audit = json.loads(report.split('<!-- P21-GATE\n', 1)[1].split('\n-->', 1)[0])
    plan = (root / 'docs/campaigns/phase4/plan.md').read_text(encoding='utf-8')
    assert audit['status'] == 'blocked' and 'P19: BLOCKED' in plan
    # Amendment A3: the manifest's paths and digests describe the shipped
    # validated implementation, not reviewed_head or today's working tree.
    base = audit['base']
    revision = audit['validated_implementation']
    assert revision == 'de0c3fac56cd00bbc48c90bc22d4a7842d79bfd3'
    for ancestor in (base, audit['reviewed_head']):
        result = subprocess.run(
            ['git', 'merge-base', '--is-ancestor', ancestor, revision],
            cwd=root, capture_output=True,
        )
        assert result.returncode == 0, f'Historical Git ancestry unavailable: {ancestor} -> {revision}'
    def historical_paths(*args):
        result = subprocess.run(['git', *args], cwd=root, capture_output=True)
        if result.returncode:
            pytest.fail(
                f'Historical Git paths unavailable: {args!r}: '
                f'{result.stderr.decode("utf-8", errors="replace")}'
            )
        # -z avoids Git quoting paths; decode only names, never blob contents.
        return sorted(normalized_path(p.decode('utf-8')) for p in result.stdout.split(b'\0') if p)

    changed = set(historical_paths('diff', '--no-renames', '--name-only', '-z', base, revision, '--'))
    assert changed == {normalized_path(path) for path in audit['reviewed_paths']}

    def tree_digest(*folders):
        paths = historical_paths('ls-tree', '-r', '--name-only', '-z', revision, '--', *folders)
        # Preserve the recorded recipe: sorted POSIX UTF-8 path, NUL, exact
        # Git blob bytes, NUL. Checkout line-ending conversion is irrelevant.
        digest = hashlib.sha256()
        for path in paths:
            digest.update(path.encode('utf-8') + b'\0')
            digest.update(git_blob(revision, path))
            digest.update(b'\0')
        return digest.hexdigest()

    assert tree_digest('service', 'ui', 'mods') == audit['production_sha256'], 'Historical production tree differs'
    assert tree_digest('tests') == audit['tests_sha256'], 'Historical tests tree differs'
    assert {'P17', 'P18', 'P19-RUNNER', 'P19-ALLOWLIST'} <= set(audit['blockers'])
    assert 'AC18: INCOMPLETE' in report and 'Actual attempts executed: 0 / 3' in report
    protected = set()
    for tree in (base, revision):
        protected.update(historical_paths(
            'ls-tree', '-r', '--name-only', '-z', tree, '--',
            '.github', 'packaging', 'service/presets', 'service/effects.json',
        ))
    assert not changed & protected

    def test_names(source):
        return {node.name for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef) and node.name.startswith('test_')}

    spec = git_blob(revision, 'docs/campaigns/phase4/spec.md').decode('utf-8')
    allowed = set(re.findall(r'^- `(tests/[^`]+)`', spec.split('## Test failure allowlist', 1)[1], re.M))
    old_paths = set(historical_paths('ls-tree', '-r', '--name-only', '-z', base, '--', 'tests'))
    reviewed_paths = set(historical_paths('ls-tree', '-r', '--name-only', '-z', revision, '--', 'tests'))
    missing = set()
    for path in sorted(changed):
        if path.startswith('tests/') and path.endswith('.py') and path in old_paths:
            old = test_names(git_blob(base, path).decode('utf-8'))
            reviewed = test_names(git_blob(revision, path).decode('utf-8')) if path in reviewed_paths else set()
            missing.update(path + '::' + name for name in old - reviewed)
    assert missing - allowed == set(audit['non_allowlisted_renames'])


@pytest.mark.parametrize('path, tree', [('service/rules.py', 'production'), ('tests/test_share.py', 'tests')])
def test_p21_frozen_integrity_rejects_altered_blobs(monkeypatch, path, tree):
    read_blob = git_blob

    def altered_blob(revision, name):
        blob = read_blob(revision, name)
        return blob + b'\n# altered historical blob\n' if name == path else blob

    monkeypatch.setitem(globals(), 'git_blob', altered_blob)
    with pytest.raises(AssertionError, match=f'Historical {tree} tree differs'):
        test_p21_reviewed_tree_integrity_and_scope()


def test_archive_traceability_selectors_exist():
    root = ROOT
    report = (root / 'docs/campaigns/phase4/real-duel.md').read_text(encoding='utf-8')
    def test_names(source):
        return {node.name for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef) and node.name.startswith('test_')}
    trace = report.split('### Requirement, acceptance and findings traceability', 1)[1].split('### Final caller enumeration', 1)[0]
    witnesses = re.findall(r'`(test_\w+\.py)::(test_\w+)`', trace)
    assert len(witnesses) >= 18
    for module, name in witnesses:
        assert name in test_names((root / 'tests' / module).read_text(encoding='utf-8')), (module, name)


def test_archive_approved_plan_prefix_and_baseline_transcript():
    root = ROOT
    report = (root / 'docs/campaigns/phase4/real-duel.md').read_text(encoding='utf-8')
    approved_plan = (root / 'docs/campaigns/phase4/plan.md').read_bytes().split(b'\n<!-- P19-STATUS -->', 1)[0]
    assert hashlib.sha256(approved_plan).hexdigest() == '5bd0de431d3bf63d19664502324669ec237d72ae48b6951a7b990a324c9c9205'
    assert hashlib.sha256(report.split('<!-- P19-BASELINE-LOG -->\n```text\n', 1)[1].split('```', 1)[0].encode('utf-8')).hexdigest() == '66f5b1df6319d2fb81bca796ec0c277487020862e8d03c57d598ee71aefdc1fa'

