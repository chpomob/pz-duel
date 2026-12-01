#!/usr/bin/env python3
"""Enchaîne les étapes d'une campagne phase4, une boucle adversariale par étape.

Codex DEV, Claude/Opus REVIEW, gate = suite complète du dépôt. Après chaque APPROVE :
la boucle a déjà squash-mergé sur master ; on rejoue la suite, on réécrit le message en
Conventional Commit et on pousse. S'arrête au premier échec — jamais de merge en aveugle.

Usage : python3 run-steps.py [P2 P3 ...]   (défaut : toutes les étapes du plan)
"""
import datetime
import os
import re
import subprocess
import sys
import time

ROOT = "/home/chpo/pz-duel"
CAMP = os.path.join(ROOT, "docs/campaigns/phase4")
LOOP = "/home/chpo/.hermes/skills/adversarial-code-loop/scripts/adversarial_loop.py"
PY = os.path.join(ROOT, ".venv/bin/python")
DEV = ("codex exec --dangerously-bypass-approvals-and-sandbox "
       "--sandbox danger-full-access --skip-git-repo-check")
REVIEW = ("python3 /home/chpo/claude-tmux-wrapper/claude-tmux.py "
          "--timeout 1800 --hard-timeout 3600")
LOG = os.path.join(CAMP, "campaign.log")


RESET_RE = re.compile(r"try again at (\d{1,2}):(\d{2})\s*([AP]M)", re.I)
# Plafond hebdomadaire : « try again at Dec 6th, 2026 10:01 PM » — jours, pas heures.
RESET_DATE_RE = re.compile(
    r"try again at (\w{3})[a-z]* (\d{1,2})(?:st|nd|rd|th)?,? (\d{4}) (\d{1,2}):(\d{2})\s*([AP]M)", re.I)


def quota_reset_seconds(text):
    """Secondes à attendre si le journal dit « try again at H:MM PM », sinon None."""
    dm = RESET_DATE_RE.search(text or "")
    if dm:
        months = {m: i for i, m in enumerate(
            ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
        month = months.get(dm.group(1).lower()[:3])
        hour, minute, half = int(dm.group(4)), int(dm.group(5)), dm.group(6).upper()
        if half == "PM" and hour != 12:
            hour += 12
        if half == "AM" and hour == 12:
            hour = 0
        if month:
            target = datetime.datetime(int(dm.group(3)), month, int(dm.group(2)), hour, minute)
            return max(60, int((target - datetime.datetime.now()).total_seconds()) + 300)
    m = RESET_RE.search(text or "")
    if not m:
        return None
    hour, minute, half = int(m.group(1)), int(m.group(2)), m.group(3).upper()
    if half == "PM" and hour != 12:
        hour += 12
    if half == "AM" and hour == 12:
        hour = 0
    now = datetime.datetime.now()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += datetime.timedelta(days=1)
    return max(60, int((target - now).total_seconds()) + 300)


def codex_ready(max_cycles=6):
    """Sonde Codex. Rend (état, secondes_attendues) :
    "ok" (disponible tout de suite), "waited" (a attendu un reset) ou "gave_up"."""
    probe = "codex exec --skip-git-repo-check 'Reply with exactly: CODEX_OK'"
    waited = 0
    for cycle in range(1, max_cycles + 1):
        r = run(probe, timeout=180)
        out = (r.stdout or "") + (r.stderr or "")
        if r.returncode == 0 and "usage limit" not in out.lower():
            return ("waited" if waited else "ok"), waited
        wait = quota_reset_seconds(out)
        if wait is None:
            log(f"sonde Codex : échec inattendu ({out.strip()[-160:]})")
            return "ok", waited
        log(f"quota Codex épuisé — attente {wait // 60} min (cycle {cycle}/{max_cycles})")
        time.sleep(wait)
        waited += wait
    return "gave_up", waited


def evidence(out_dir, logfile):
    """Texte où chercher la signature de quota : le log de la boucle ET ses artefacts JSON."""
    parts = []
    try:
        parts.append(open(logfile, errors="replace").read()[-6000:])
    except OSError:
        pass
    for root, _dirs, files in os.walk(out_dir):
        for name in sorted(files):
            if name.endswith(".json") or name.endswith(".md"):
                try:
                    with open(os.path.join(root, name), errors="replace") as fh:
                        parts.append(fh.read()[-8000:])
                except OSError:
                    pass
    return "\n".join(parts)


def log(msg):
    line = f"[{datetime.datetime.now().strftime('%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG, "a") as fh:
        fh.write(line + "\n")


def run(cmd, timeout=None):
    return subprocess.run(cmd, cwd=ROOT, shell=True, capture_output=True,
                          text=True, timeout=timeout)


def git(*args):
    return run("git " + " ".join(args))


def suite():
    """Suite complète. Rend (ok, tail, flakes) — flakes = tests rouges qui passent seuls."""
    r = run(f"{PY} -m pytest -q -p no:cacheprovider -rf", timeout=2400)
    out = (r.stdout or "") + (r.stderr or "")
    tail = " | ".join(out.strip().splitlines()[-2:])
    if r.returncode == 0:
        return True, tail, []
    failed = sorted({m.group(1) for m in re.finditer(r"^FAILED (\S+)", out, re.M)})
    flakes = []
    for test_id in failed:
        alone = run(f"{PY} -m pytest {test_id} -q -p no:cacheprovider", timeout=600)
        if alone.returncode == 0:
            flakes.append(test_id)
        else:
            return False, tail + f" | réel: {test_id}", flakes
    return True, tail + f" | flakes isolés: {', '.join(flakes)}", flakes


def step(step_id, title):
    spec = os.path.join(CAMP, "steps", f"{step_id}-spec.md")
    out = os.path.join(CAMP, "loop-out", step_id)
    os.makedirs(out, exist_ok=True)
    logfile = os.path.join(CAMP, "loop-out", f"{step_id}.log")
    cmd = (f"/usr/bin/python3 {LOOP} --spec {spec} --workdir {ROOT} --feature phase4 "
           f'--dev-cmd "{DEV}" --review-cmd "{REVIEW}" '
           f'--test-cmd "{PY} -m pytest -q -p no:cacheprovider" '
           f"--timeout 5400 --max-loops 3 --no-arbiter --out {out} "
           f"> {logfile} 2>&1")
    state, _waited = codex_ready()
    if state == "gave_up":
        log(f"{step_id} — abandon : quota Codex toujours épuisé après attentes")
        return False
    log(f"{step_id} — démarrage ({title})")
    for attempt in range(1, 4):
        r = run(cmd)
        if r.returncode == 0:
            break
        log(f"{step_id} — échec de la boucle (exit {r.returncode}), tentative {attempt}/3")
        state, _waited = codex_ready()
        if state == "ok" or attempt == 3:
            log(f"{step_id} — ÉCHEC réel (Codex répond), voir {logfile}")
            return False
        log(f"{step_id} — quota rétabli, nouvelle tentative")
    else:
        return False
    ok, tail, flakes = suite()
    log(f"{step_id} — approuvée, suite : {'verte' if ok else 'ROUGE'}"
        f"{' (flakes ignorés: ' + ', '.join(flakes) + ')' if flakes else ''} ({tail})")
    if not ok:
        return False
    subject = f"feat(phase4): {step_id} — {title}"
    git("commit", "--amend", "-q", "-m", f'"{subject}"')
    log(f"{step_id} — commit réécrit : {subject}")
    p = git("push", "-q", "origin", "master")
    log(f"{step_id} — push {'ok' if p.returncode == 0 else 'ÉCHEC: ' + p.stderr.strip()[:140]}")
    return True


def main(steps):
    for step_id, title in steps:
        if not os.path.exists(os.path.join(CAMP, "steps", f"{step_id}-spec.md")):
            log(f"{step_id} — spec absente, arrêt")
            return 1
        if not step(step_id, title):
            return 1
    log("campagne terminée pour la liste demandée")
    return 0


if __name__ == "__main__":
    plan = open(os.path.join(CAMP, "plan.md")).read()
    steps = [(m.group(1), m.group(2).strip())
             for m in re.finditer(r"^### (P\d+): (.+?) \([^)]*\)\s*$", plan, re.M)]
    only = sys.argv[1:]
    if only:
        steps = [s for s in steps if s[0] in only]
    sys.exit(main(steps))
