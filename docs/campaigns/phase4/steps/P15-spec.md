---
name: phase4-p15
step: P15
based-on: docs/campaigns/phase4/plan.md
spec: docs/campaigns/phase4/spec.md
---

# P15 — Block accidental external networking in the default suite

## Problème

Add a default autouse network guard allowing numeric loopback IPv4/IPv6 and locally resolved localhost, while refusing non-loopback resolution, TCP connects/connect_ex, UDP sends/sendto/sendmsg where supported, and connected datagram sends before any external I/O. Cover common resolution APIs as well as HTTP's underlying sockets. Permit explicit `pz_integration` tests only when positively selected, retaining the existing collection skip contract; a negated marker expression must not disable the guard. Update existing UPnP/local-IP/readiness fixtures to use their dependency doubles or loopback services rather than live discovery, preserving discovery-failure and resource-cleanup assertions. Run `tests/test_preflight.py` unchanged under the guard to retain local bind/install/platform checks; no preflight test rewrite is planned. Python guards do not sandbox child processes: constrain executable launcher tests to loopback and their fake game/preparation environment, and audit spawned commands for network access. Never allow broad private-network or test-wide exemptions merely to make a test pass.

## Exigences de la spec couvertes

- **R7** — Add regression coverage for the new start and replace only assertions that intentionally contradict R1–R6, retaining equivalent unrelated protection for security, replay, contract/probe checks, announcements and platform launch behavior. The service must remain standard-library-only. The default test run must reject accidental non-loopback network access, including readiness/go attempts, while permitting loopback doubles; real-game integration remains explicit opt-in. Deliver a passing full default suite on Python 3.12, 3.13 and 3.14 on Linux and Windows, and preserve the existing build and release workflow checks without broadening their scope.

## Critères d'acceptation de cette étape

Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :

AC16: deliberate non-loopback HTTP, DNS and UDP operations fail locally before a spy underlying I/O function is invoked; loopback HTTP/TCP/UDP and IPv6 where available work. Use an isolated nested pytest run proving a newly introduced external request fails by default and that ordinary marker selections do not opt into real-game access. Run readiness/timeout tests with loopback doubles and no game installed; retain explicit integration availability.

Critères de la spec cités, texte intégral :

- **AC16** (R7) — Deliberate non-loopback HTTP, DNS and datagram attempts from default tests fail locally with 0 external requests sent. The readiness/timeout suite succeeds with loopback doubles and no real game installation. A regression demonstrates that adding an accidental external request fails the default run, while real-game tests remain available only by explicit integration selection.

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    tests/conftest.py, tests/test_phase4.py, tests/test_upnp.py, tests/test_share.py, tests/test_api_security.py, tests/test_guest_launcher.py

- Ne modifier aucun autre fichier de production. Si un fichier hors liste doit changer, tu t'arrêtes et tu
  l'écris dans le rapport plutôt que de l'éditer.
- Ne supprimer ni affaiblir un test existant. Seuls les tests nommés dans la « test failure allowlist » de
  `docs/campaigns/phase4/spec.md` peuvent être remplacés, et leur garantie non obsolète doit être conservée.
- Python **stdlib uniquement** : aucune dépendance nouvelle, `tests/test_stdlib_only.py` reste vert.
- Aucun changement de sandbox, d'équilibrage, de packaging, de CI ni de publication Workshop.

## Leçon de la tentative précédente (01/12/2026)

La première tentative a été coupée par le quota hebdomadaire Codex, pas par le code. Son diff partiel est
conservé dans `docs/campaigns/phase4/steps/P15-attempt1.patch` — **base de lecture**, pas à appliquer
aveuglément : la suite complète doit rester verte en moins de 20 minutes et aucun test ne doit dépendre
d'une vraie résolution DNS ou d'un vrai réseau.

## Risques identifiés

Guarding only `socket.connect` leaves DNS/datagrams open; hostname resolution itself may send traffic; subprocess PowerShell bypasses Python monkeypatches; an overly broad integration exemption defeats isolation for ordinary tests.

## Vérification

- Gate de l'étape : `/home/chpo/pz-duel/.venv/bin/python -m pytest -q -p no:cacheprovider`
- La **suite complète** doit être verte à la fin de l'étape, pas seulement les tests ajoutés.
- Les critères ci-dessus doivent être prouvés par des tests, pas par une affirmation dans le rapport.

## Commit attendu

`feat(phase4): P15 — Block accidental external networking in the default suite` (préfixe `fix`/`test`/`docs` si c'est le contenu réel)
