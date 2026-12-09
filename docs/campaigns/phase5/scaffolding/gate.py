#!/usr/bin/env python3
"""Gate de suite d'une étape de la phase 5.

Le plan autorise les assertions obsolètes à rester rouges **jusqu'à l'étape qui les migre**.
Le gate désélectionne donc les sélecteurs de l'allowlist dont l'étape propriétaire est
postérieure à l'étape courante, et exécute tout le reste. À P18 (ou sans --step), rien n'est
désélectionné : c'est la suite complète.

Usage : gate.py --step P3 [--dry-run] [-- pytest args...]
"""
import os
import re
import sys

ROOT = "/home/chpo/pz-duel"
CAMP = os.path.join(ROOT, "docs/campaigns/phase5")
PY = os.path.join(ROOT, ".venv/bin/python")


def ownership():
    """sélecteur `tests/x.py::test_y` -> étape propriétaire, depuis la table du plan.

    La table principale vit sous « Assertion migration ownership » ; les amendements datés en
    ajoutent des lignes plus bas. On scanne donc tout le plan, en ne retenant que les lignes
    dont la deuxième cellule est exactement `Pn`.
    """
    plan = open(os.path.join(CAMP, "plan.md"), encoding="utf-8").read()
    owners = {}
    for line in plan.splitlines():
        if not line.startswith("| `tests/"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 2:
            continue
        owner = cells[1]
        if not re.fullmatch(r"P\d+", owner):
            continue
        for sel in re.findall(r"`(tests/[\w/]+\.py::\w+)`", cells[0]):
            owners[sel] = int(owner[1:])
    return owners


def main(argv):
    step = None
    dry = False
    extra = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--step":
            step = int(argv[i + 1].lstrip("P"))
            i += 2
        elif a == "--dry-run":
            dry = True
            i += 1
        else:
            extra.append(a)
            i += 1
    owners = ownership()
    pending = sorted(sel for sel, owner in owners.items() if step is not None and owner > step)
    missing = [sel for sel in pending if not os.path.exists(os.path.join(ROOT, sel.split("::")[0]))]
    if missing:
        print(f"gate: fichier absent pour {missing}", file=sys.stderr)
        return 2
    cmd = [PY, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    for sel in pending:
        cmd += ["--deselect", sel]
    cmd += extra
    print("gate: étape", "complète" if step is None else f"P{step}",
          f"— {len(pending)} sélecteurs en attente désélectionnés", file=sys.stderr)
    if dry:
        print(" ".join(cmd))
        return 0
    os.chdir(ROOT)
    os.execv(cmd[0], cmd)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
