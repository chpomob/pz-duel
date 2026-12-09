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
        ('signal is recorded but never clears the latch or starts the game automatically', 'sans lever le verrou ni lancer automatiquement le jeu'),
        ('stays degraded even if everyone became ready late', 'reste dégradé même si tout le monde est devenu prêt entre-temps'),
        ('from that decision and restores access to the **same go**', 'depuis cette décision et redonne accès au **même go**'),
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
    # reviewed_head precedes P21's implementation. The recorded digests and CI
    # results pin validated_implementation, which also includes that reviewed head.
    revision = audit['validated_implementation']
    for ancestor in (audit['base'], audit['reviewed_head']):
        result = subprocess.run(
            ['git', 'merge-base', '--is-ancestor', ancestor, revision],
            cwd=root, capture_output=True,
        )
        assert result.returncode == 0, f'Historical Git ancestry unavailable: {ancestor} -> {revision}'
    changed = set(git_paths('diff', '--name-only', audit['base'], revision, '--'))
    assert changed == {normalized_path(path) for path in audit['reviewed_paths']}
    def tree_digest(*folders):
        paths = git_paths('ls-tree', '-r', '--name-only', revision, '--', *folders)
        return hashlib.sha256(b''.join(p.encode() + b'\0' + git_blob(revision, p) + b'\0' for p in paths)).hexdigest()
    assert tree_digest('service', 'ui', 'mods') == audit['production_sha256'], 'Historical production tree differs'
    assert tree_digest('tests') == audit['tests_sha256'], 'Historical tests tree differs'
    assert {'P17', 'P18', 'P19-RUNNER', 'P19-ALLOWLIST'} <= set(audit['blockers'])
    assert 'AC18: INCOMPLETE' in report and 'Actual attempts executed: 0 / 3' in report
    assert not any(x in changed for x in git_paths('ls-tree', '-r', '--name-only', revision, '--', '.github', 'packaging', 'service/presets', 'service/effects.json'))
    def test_names(source):
        return {node.name for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef) and node.name.startswith('test_')}
    spec = (root / 'docs/campaigns/phase4/spec.md').read_text(encoding='utf-8')
    allowed = set(re.findall(r'^- `(tests/[^`]+)`', spec.split('## Test failure allowlist', 1)[1], re.M))
    missing = set()
    for path in sorted(changed):
        if path.startswith('tests/') and path.endswith('.py'):
            old_paths = git_paths('ls-tree', '--name-only', audit['base'], '--', path)
            if old_paths:
                old = git_blob(audit['base'], path).decode('utf-8')
                reviewed = git_blob(revision, path).decode('utf-8')
                missing.update(path + '::' + name for name in test_names(old) - test_names(reviewed))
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

