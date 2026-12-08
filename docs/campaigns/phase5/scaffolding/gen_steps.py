#!/usr/bin/env python3
"""Génère les specs d'étape de la phase 5 depuis plan.md et spec.md.

Chaque `docs/campaigns/phase5/steps/Pn-spec.md` reprend la section du plan (description,
fichiers, tests, risques) et y joint le texte intégral des exigences et critères cités.
"""
import os
import re

CAMP = os.path.join("/home/chpo/pz-duel", "docs/campaigns/phase5")
PLAN = open(os.path.join(CAMP, "plan.md"), encoding="utf-8").read()
SPEC = open(os.path.join(CAMP, "spec.md"), encoding="utf-8").read()

REQS = {int(m.group(1)): m.group(2).strip()
        for m in re.finditer(r"^- R(\d+): (.+)$", SPEC, re.M)}
ACS = {}
for m in re.finditer(r"^- AC(\d+) \(R\d+\): (.+)$", SPEC, re.M):
    ACS[int(m.group(1))] = m.group(2).strip()


def ids(text, prefix):
    found = set()
    for lo, hi in re.findall(rf"{prefix}(\d+)\s*[–-]\s*{prefix}(\d+)", text):
        found.update(range(int(lo), int(hi) + 1))
    found.update(int(m) for m in re.findall(rf"{prefix}(\d+)", text))
    return sorted(found)


def section_body(plan, step_id):
    m = re.search(rf"^### {step_id}: (.+?) \(([^)]*)\)\s*$", plan, re.M)
    if not m:
        raise SystemExit(f"étape {step_id} absente du plan")
    start = m.end()
    nxt = re.search(r"^### |\Z", plan[start:], re.M)
    return m.group(1).strip(), m.group(2), plan[start:start + nxt.start()]


def field(body, name):
    m = re.search(rf"^- \*\*{name}:\*\* (.+?)(?=\n- \*\*|\Z)", body, re.S | re.M)
    return " ".join(m.group(1).split()) if m else ""


def files(body):
    raw = field(body, "Files")
    return [f.strip() for f in raw.strip("[]").split(",") if f.strip()]


STEPS = [(m.group(1), m.group(2).strip())
         for m in re.finditer(r"^### (P\d+): (.+?) \(([^)]*)\)\s*$", PLAN, re.M)]
GRID = open(os.path.join(CAMP, "plan.md"), encoding="utf-8").read()
# Couverture R -> AC par la table du plan, et AC -> étape par les tests de chaque étape.
COVER = {}
for m in re.finditer(r"^\| R(\d+) \| ([^|]+) \| ([^|]+) \|$", GRID, re.M):
    COVER[int(m.group(1))] = ids(m.group(3), "AC")

COMMON = """## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    {files}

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
- Avant de rendre : suite complète `{py} -m pytest -q` verte, ou l'échec nommé dans le rapport.

## Rappel de campagne

- Spec : `docs/campaigns/phase5/spec.md` (amendement A1 inclus). Plan : `docs/campaigns/phase5/plan.md`.
- L'étape est approuvée par la revue adversariale ; un APPROVE ne remplace pas la suite complète.
- Journal de campagne : `docs/campaigns/phase5/campaign.log`.
"""


def main():
    out = os.path.join(CAMP, "steps")
    os.makedirs(out, exist_ok=True)
    for step_id, title in STEPS:
        if step_id == "P18":
            continue
        title, reqs, body = section_body(PLAN, step_id)
        desc, deps, tests, risks = (field(body, k) for k in
                                    ("Description", "Dependencies", "Tests", "Risks"))
        files_ = files(body)
        r_ids = ids(reqs, "R")
        ac_ids = ids(tests, "AC") or sorted({a for r in r_ids for a in COVER.get(r, [])})
        lines = [f"---\nname: phase5-{step_id.lower()}\nstep: {step_id}\n"
                 f"based-on: docs/campaigns/phase5/plan.md\nspec: docs/campaigns/phase5/spec.md\n---\n",
                 f"# {step_id} — {title}\n",
                 "## Problème\n", desc + "\n",
                 "## Exigences de la spec couvertes\n"]
        lines += [f"- **R{r}** — {REQS[r]}\n" for r in r_ids if r in REQS]
        lines += ["\n## Critères d'acceptation de cette étape\n",
                  "Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :\n",
                  tests + "\n", "\nCritères de la spec cités, texte intégral :\n"]
        lines += [f"- **AC{a}** — {ACS[a]}\n" for a in ac_ids if a in ACS]
        lines += ["\n## Risques\n", risks + "\n",
                  "\n## Dépendances\n", deps + "\n",
                  "\n", COMMON.format(files=", ".join(files_), py="/home/chpo/pz-duel/.venv/bin/python")]
        path = os.path.join(out, f"{step_id}-spec.md")
        open(path, "w", encoding="utf-8").write("".join(lines))
        print(f"{step_id}: {len(r_ids)} R, {len(ac_ids)} AC, {len(files_)} fichiers")


if __name__ == "__main__":
    main()
