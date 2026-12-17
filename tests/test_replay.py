"""R6 : rejeu d'un journal et télémétrie (AC45, AC46, AC47, AC63, AC64, AC76).

Les fixtures de `tests/fixtures/` sont figées : chacune sort d'un flux scripté ci-dessous,
passé par `MatchCore.advance` et `Journal`, sans passer par le rejeu. Les tests assertent
des valeurs littérales, pour que le rejeu ne soit pas jugé contre lui-même. Pour en
régénérer une après un changement voulu : `PYTHONPATH=. python tests/test_replay.py`.

P13: capture indépendante, sans régénérer ces fixtures ni les attentes littérales :
`PYTHONPATH=. python tests/test_replay.py --capture-phase4-baseline --output-dir "$(mktemp -d)"`.
Utiliser un dossier neuf à chaque capture pour vérifier la reproductibilité. L'oracle JSON
sur stdout doit être relu puis copié explicitement dans PHASE4_ORACLE ci-dessous.
"""

from __future__ import annotations

import ast
import argparse
import hashlib
import inspect
import io
import json
import os
import random
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

import pytest

from service import replay, rules
from service.journal import Journal, read_journal
from service.protocol import PROTOCOL_VERSION, parse_event
from service.rules import MatchCore, load_effects, load_runtime, load_table, rules_hash

FIXTURES = Path(__file__).resolve().parent / "fixtures"
PRESET_PATH = Path(rules.__file__).resolve().parent / "presets" / "duel_rapide.json"
ROOT = FIXTURES.parent.parent
T0_MS = 1_793_830_000_000
TICK_S = 0.25
SPAWN = {"kind": "spawn_pop", "n": 2, "distance": [30, 60], "warn_s": 6}
SPRINTER = {"kind": "spawn_sprinter", "n": 1, "distance": [40, 70], "warn_s": 10}
KILL_RULE = {"id": "kill_spawn", "when": "atom(zombie_kill)", "effects": [SPAWN]}
SERIES_RULE = {
    "id": "series",
    "when": "atom(build).then(atom(zombie_kill), within=30s)",
    "effects": [SPRINTER],
}
BEAT = {"age": 1, "players": [], "hp": None, "kills": None}
FORFEIT = {"outcome": "forfeit", "winner": "A", "reason": "absence de B"}
PHASE4_REVISION = "aa8681f883b7e640a14388a164acd2dd0f1d6c5e"
PHASE4_FIXTURE = "phase4_start_coordinator.jsonl"


def compatibility_copies(directory):
    """Fixed recipes, shared verbatim with the isolated historical observer.

    Only temporary copies are changed. Keep record numbers and the precise cut offsets:
    renumbering or rewriting the preserved inputs could conceal a replay regression.
    """
    copies = {}
    for name in ("replay_1000", "replay_clock", "restart_records", "summary_known",
                 "phase4_start_coordinator"):
        copies["tail_" + name] = (directory / (name + ".jsonl")).read_bytes()[:-5]
    clock = (directory / "replay_clock.jsonl").read_bytes()
    lines = clock.splitlines(keepends=True)
    for n in (46, 47, 52):
        copies[f"cut_clock_{n}"] = b"".join(lines[:n - 1]) + lines[n - 1][:40]

    def changed(label, source="replay_clock", *, drop=(), limit=None, field=None, value=None,
                remove=False):
        records = [json.loads(line) for line in
                   (directory / (source + ".jsonl")).read_bytes().splitlines()]
        records = [r for r in records if r["n"] not in drop
                   and (limit is None or r["n"] <= limit)]
        if field:
            n, *keys = field
            target = next(r for r in records if r["n"] == n)
            for key in keys[:-1]:
                target = target[key]
            if remove:
                del target[keys[-1]]
            else:
                target[keys[-1]] = value
        copies[label] = "".join(json.dumps(r, ensure_ascii=False) + "\n"
                                for r in records).encode("utf-8")

    # The target is a fixed command ordinal, not a byte offset.
    records = [json.loads(line) for line in
               (directory / "replay_1000.jsonl").read_bytes().splitlines()]
    target_n = [r for r in records if r["type"] == "command"][100]["n"]
    changed("distance", "replay_1000", field=(target_n, "data", "command", "distance"),
            value=[31, 60])
    changed("missing_command", drop=(47,))
    changed("missing_restart", "restart_records", drop=(8,))
    changed("event_clock", field=(27, "mt"), value=65.25)
    changed("missing_t0", field=(15, "data", "t0_ms"), remove=True)
    changed("missing_server_state", drop=(39,))
    changed("missing_probes", drop=(8, 11))
    for label, mt in (("fractional", 5.1), ("negative", -0.25), ("string", "5")):
        changed("mt_" + label, field=(21, "mt"), value=mt)
    for key in ("duration_s", "runtime", "effects"):
        changed("missing_" + key, field=(1, "data", key), remove=True)
    changed("missing_event_time", field=(16, "data", "t_ms"), remove=True)
    changed("earlier_gap_in_cut", drop=(30,), limit=51)
    changed("closed_tick_gap", drop=(47,), limit=48)
    changed("closed_tick_late_gap", drop=(17,), limit=18)
    # Also alter the new preserved input, rather than only testing old error fixtures.
    new = [json.loads(line) for line in
           (directory / "phase4_start_coordinator.jsonl").read_bytes().splitlines()]
    n = next(r["n"] for r in new if r["type"] == "command")
    changed("coordinator_command", "phase4_start_coordinator",
            field=(n, "data", "command", "distance"), value=[31, 60])
    copies.update(empty=b"", absent=None, malformed=b"{}\nnot-json\n{}\n")
    return copies


def replay_observation(path, root, *, commands=True):
    """Observe APIs and real CLI processes; no expected value comes from this function.

    This function's source is executed with baseline imports during opt-in capture.
    The ordinary tests use today's imports and compare with the reviewed literal.
    """
    def outcome(call):
        try:
            return {"value": call()}
        except (replay.ReplayError, ValueError, OSError) as exc:
            # Missing-file errors use a stable name, never a temporary absolute path.
            message = str(exc).replace(repr(str(path)), repr(path.name))
            return {"error": type(exc).__name__, "message": message.replace(str(path), path.name)}

    result = {}
    if path.exists():
        result["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    else:
        result["sha256"] = None
    content = outcome(lambda: read_journal(path))
    if "error" in content:
        result["read_journal"] = content
    else:
        records, incomplete = content["value"]
        result["read_journal"] = {"records": len(records), "incomplete": incomplete is not None}
        produced = outcome(lambda: replay.replay_records(records))
        if "error" in produced:
            result["replay_records"] = produced
        else:
            output = produced["value"]
            result["replay_records"] = {
                "records": len(output),
                "sha256": hashlib.sha256(json.dumps(
                    output, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ).encode("utf-8")).hexdigest(),
            }
            if commands:
                result["replay_records"]["commands"] = [r for r in output if r["type"] == "command"]
            result["first_gap"] = outcome(lambda: replay.first_gap(records, output))
        result["summarize"] = outcome(lambda: replay.summarize(records))
    # -I ignores PYTHONPATH/user site and script cwd; insert only the selected source root.
    bootstrap = ("import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); "
                 "runpy.run_module('service.replay',run_name='__main__')")
    for key, args in (("cli", []), ("cli_summary", ["--summary"])):
        done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", bootstrap,
                               str(root), *args, path.name], cwd=path.parent,
                              capture_output=True, encoding="utf-8", timeout=30)
        result[key] = {"exit_code": done.returncode, "stdout": done.stdout, "stderr": done.stderr}
    return result


# Only this driver imports historical helpers. It runs in an isolated interpreter;
# never execute the current test module inside that interpreter to obtain Flow.
PHASE4_DRIVER = r'''
import hashlib
import inspect
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

root, output_dir, revision = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
assert Path.cwd().resolve() == root.resolve()
sys.path[:0] = [str(root), str(root / "tests")]
from service import engine, state, rules, journal, replay
import test_replay as baseline_flow
import test_phase4 as baseline_coordinator
from service.journal import read_journal

origins = {}
for module in (engine, state, rules, journal, replay, baseline_flow, baseline_coordinator):
    origin = Path(module.__file__).resolve()
    assert origin.is_relative_to(root.resolve()), (module.__name__, origin)
    origins[module.__name__] = {
        "path": origin.relative_to(root).as_posix(),
        "sha256": hashlib.sha256(origin.read_bytes()).hexdigest(),
    }
assert baseline_flow.Flow is not None
assert baseline_flow.Journal is journal.Journal
assert baseline_coordinator.CoordinatorMatch.__module__ == "test_phase4"
for helper in (baseline_flow.Flow, baseline_flow.make_table,
               baseline_coordinator.CoordinatorMatch):
    assert Path(inspect.getfile(helper)).resolve().is_relative_to(root.resolve())

def forbidden(*args, **kwargs):
    raise AssertionError("Capture must never launch a client, server or network listener")

with tempfile.TemporaryDirectory() as work:
    work = Path(work)
    runtime, catalog = rules.load_runtime(), rules.load_effects()
    # Flow normally reserves ten seconds for its lobby. Inject a 250-second lead
    # for this script, restoring its fixed game origin before start/send/answer.
    with patch.object(baseline_flow, "T0_MS", baseline_flow.T0_MS - 240_000):
        flow = baseline_flow.Flow(work / "game", baseline_flow.make_table(baseline_flow.KILL_RULE),
                                  runtime, catalog)
    wall, mono = SimpleNamespace(now=0.0), SimpleNamespace(now=0.0)
    utc_origin = (baseline_flow.T0_MS - 250_000) / 1000

    def elapsed(seconds):
        mono.now = float(seconds)
        wall.now = utc_origin + seconds
        flow.now_ms = round(wall.now * 1000)

    elapsed(0)
    secrets = ("P13-SYNTHETIC-INVITATION-A", "P13-SYNTHETIC-INVITATION-B",
               "P13-SYNTHETIC-PASSWORD-A", "P13-SYNTHETIC-PASSWORD-B")
    with patch.object(engine.uuid, "uuid4", side_effect=[UUID(int=1), UUID(int=2)]):
        coordinator = engine.Engine(
            "real", runtime=runtime, clock=lambda: wall.now, monotonic=lambda: mono.now,
            matches_dir=work / "matches", client_launcher=forbidden, server_factory=forbidden)
        coordinator._change_state(lambda current: setattr(current, "config", {
            "mode": "referee", "host_password": secrets[2], "password": secrets[3],
            "code": "P13-SYNTHETIC-CODE"}))
        coordinator._share_token_a, coordinator._share_token = secrets[:2]
        match = baseline_coordinator.CoordinatorMatch(coordinator, work / "unused", wall)
        # Never splice or renumber journals: discard the adapter's empty writer first.
        match.close()
        match._journal = flow.journal
        coordinator._match = match
        match.enter_phase("contract")
        lobby = baseline_coordinator.open_coordinator(coordinator)
        elapsed(10)
        assert coordinator.submit_ready("A", lobby, invitation_token=secrets[0])["go"] is None
        elapsed(120)
        assert coordinator.start_status("B", lobby, invitation_token=secrets[1])["timeout_latched"]
        go = coordinator.continue_start(lobby)["go"]
        assert go
        elapsed(240)
        assert coordinator.start_status("B", lobby, invitation_token=secrets[1])["timeout_latched"]
        assert coordinator.continue_start(lobby)["go"] == go
        for side, token in zip(("A", "B"), secrets[:2]):
            assert coordinator.start_status(side, lobby, invitation_token=token)["go"] == go
        match.observe(A="P13-player-A", B="P13-player-B")
        assert coordinator.snapshot()["start"]["start_eligible"]

    flow.start()
    flow.send(1)
    flow.answer(1.25, 1)
    flow.send(25, side="B")
    flow.answer(25.25, 2, side="A")
    flow.to(60)
    flow.close(("state", {"phase": "over"}))
    payload = flow.journal.path.read_bytes()
    records = read_journal(flow.journal.path).records
    assert [r["n"] for r in records] == list(range(1, len(records) + 1))
    assert all(secret.encode() not in payload for secret in secrets)
    facts = [r["data"] for r in records if "start" in r["data"]]
    assert [r["start"] for r in facts] == ["ready", "timeout", "continue", "go", "timeout", "continue"]
    assert [(r["start"], r["phase"], r["missing"]) for r in facts if "phase" in r] == [
        ("timeout", "readiness", ["B"]), ("continue", "readiness", ["B"]),
        ("timeout", "arrival", ["A", "B"]), ("continue", "arrival", ["A", "B"])]
    produced = replay.replay_records(records)
    assert any(r["type"] == "command" for r in produced)
    assert replay.first_gap(records, produced) is None

    # Observe existing fixtures directly from git archive; only the new one is generated.
    fixtures = {name: replay_observation(root / "tests" / "fixtures" / (name + ".jsonl"), root)
                for name in baseline_flow.SCRIPTS}
    fixtures["phase4_start_coordinator"] = replay_observation(flow.journal.path, root)
    for observed in fixtures.values():
        assert observed["first_gap"] == {"value": None}
        assert observed["replay_records"]["commands"]
        assert observed["cli"]["exit_code"] == observed["cli_summary"]["exit_code"] == 0
    # Recipes need one directory with the four untouched archived inputs and the new input.
    directory = work / "inputs"
    directory.mkdir()
    for name in baseline_flow.SCRIPTS:
        (directory / (name + ".jsonl")).write_bytes(
            (root / "tests" / "fixtures" / (name + ".jsonl")).read_bytes())
    (directory / "phase4_start_coordinator.jsonl").write_bytes(payload)
    copies = {}
    for name, content in compatibility_copies(directory).items():
        path = work / (name + ".jsonl")
        if content is not None:
            path.write_bytes(content)
        copies[name] = replay_observation(path, root, commands=False)
    oracle = {"revision": revision, "imports": origins,
              "match_core_sha256": hashlib.sha256(inspect.getsource(rules.MatchCore).encode()).hexdigest(),
              "fixtures": fixtures, "copies": copies}
    # Validate everything before publishing, and never replace an existing preserved input.
    output_dir.mkdir(parents=True, exist_ok=True)
    with (output_dir / "phase4_start_coordinator.jsonl").open("xb") as target:
        target.write(payload)
    print(json.dumps(oracle, ensure_ascii=False, sort_keys=True, indent=2))
'''


def capture_phase4_baseline(output_dir):
    """Extract the complete fixed tree, then delegate exclusively to baseline imports."""
    destination = Path(output_dir).resolve() / PHASE4_FIXTURE
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite preserved fixture: {destination.name}")
    try:
        archive = subprocess.run(["git", "archive", PHASE4_REVISION], cwd=ROOT,
                                 capture_output=True, check=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"Required replay history unavailable: {PHASE4_REVISION}; "
                           "use a full-history checkout") from exc
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch).resolve()
        with tarfile.open(fileobj=io.BytesIO(archive)) as tree:
            tree.extractall(root, filter="data")
        source = (inspect.getsource(compatibility_copies) + "\n" +
                  inspect.getsource(replay_observation) + "\n" + PHASE4_DRIVER)
        done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", source,
                               str(root), str(destination.parent), PHASE4_REVISION],
                              cwd=root, capture_output=True, encoding="utf-8", timeout=180)
        if done.returncode:
            raise RuntimeError("Isolated phase-4 capture failed:\n" + done.stderr)
        return json.loads(done.stdout)


def make_table(*rule_list: dict, cooldown_s=20, threats=6, concurrent=4, duration_s=600) -> dict:
    raw = {
        "id": "essai",
        "label": "Essai",
        "tagline": "table de test",
        "duration_s": duration_s,
        "day_length": 1,
        "mods": ["duelcore"],
        "atoms": ["zombie_kill", "build"],
        "rules": list(rule_list),
        "modifiers": {},
        "budget": {
            "threats_per_minute": threats,
            "concurrent_effects": concurrent,
            "per_effect_cooldown_s": cooldown_s,
        },
        "score": {"points": {"zombie_kill": 1}},
        "disconnect_grace_s": 120,
        "summary": ["essai"],
    }
    runtime = load_runtime()
    return load_table(raw, load_effects(), runtime["limits"])


class Flow:
    """Match scripté : joue le rôle de `pump`, sans transport ni serveur.

    Entre `start` et la fin, `to` avance le cœur et journalise ce qu'il rend, ce que fera
    `RealMatch`. Le temps est celui du script : aucune horloge n'est lue.
    """

    def __init__(self, dir, table, runtime, catalog, duration_s=None):
        self.table = table
        self.runtime = runtime
        self.catalog = catalog
        self.duration_s = table["duration_s"] if duration_s is None else duration_s
        self.now_ms = T0_MS - 10_000
        self.seqs = {"A": 0, "B": 0}
        self.probes: list[int] = []
        self.core: MatchCore | None = None
        self.journal = Journal(dir, clock=lambda: self.now_ms)
        start = {
            "match_id": "m1",
            "preset": table,
            "rules_hash": rules_hash(table),
            "ports": runtime["ports"],
            "protocol": PROTOCOL_VERSION,
            "runtime": runtime,
            "effects": catalog,
            "duration_s": self.duration_s,
            "day_length": table["day_length"],
        }
        self.journal.write("match_start", start)

    def line(self, te_s, kind="zombie_kill", side="A", src=None, data=None) -> dict:
        src = src or side
        self.seqs[src] += 1
        line = {
            "v": 1,
            "boot": 1,
            "seq": self.seqs[src],
            "t_ms": T0_MS + round(te_s * 1000),
            "src": src,
            "side": side,
            "kind": kind,
            "data": {"origin": "world"} if data is None else data,
        }
        return dict(parse_event(line, self.catalog))

    def probe(self, side: str) -> None:
        seq = len(self.probes) + 1
        params = {k: v for k, v in self.runtime["probe_spawn"].items() if k != "origin"}
        origin = self.runtime["probe_spawn"]["origin"]
        command = {"v": PROTOCOL_VERSION, "seq": seq, "kind": "probe_spawn", **params}
        data = {"command": {**command, "origin": origin}, "latency_ms": None}
        self.journal.write("command", data, side)
        self.probes.append(seq)

    def start(self) -> None:
        self.now_ms = T0_MS
        self.journal.write("state", {"phase": "running", "t0_ms": T0_MS}, mt=0)
        self.core = MatchCore(self.table, self.runtime, self.catalog, T0_MS, self.duration_s)
        for seq in self.probes:
            self.core.reserve_seq(seq)

    def to(self, mt_s: float) -> None:
        self.now_ms = max(self.now_ms, T0_MS + round(mt_s * 1000))
        for record in self.core.advance(T0_MS + round(mt_s * 1000)):
            self.journal.write(**record)

    def submit(self, te_s, kind="zombie_kill", side="A", src=None, data=None) -> None:
        self.core.submit_event(self.line(te_s, kind, side, src, data))

    def send(self, mt_s, te_s=None, kind="zombie_kill", side="A", src=None, data=None) -> None:
        """Fait traiter un événement au tick `mt_s`, daté de `te_s` s'il est en retard."""
        self.to(mt_s - TICK_S)
        self.submit(mt_s if te_s is None else te_s, kind, side, src, data)
        self.to(mt_s)

    def answer(self, mt_s: float, cmd_seq: int, side="B") -> None:
        data = {"seq": cmd_seq, "status": "applied", "spawned": 2}
        self.send(mt_s, kind="cmd_result", side=side, data=data)

    def close(self, *lines: tuple[str, dict]) -> None:
        for type, data in lines:
            self.journal.write(type, data, mt=self.core.mt)
        self.journal.close()


def script_replay_1000(flow: Flow) -> None:
    """1000 `event` sur 2 camps : kills, blessures, retards, `side` nul et `cmd_result`."""
    rng = random.Random(1000)
    flow.start()
    answered = 0
    for index in range(1000):
        mt = TICK_S * (4 + index * 5)
        side = "A" if rng.random() < 0.5 else "B"
        draw = rng.random()
        late = 1.5 if rng.random() < 0.1 else 0
        if draw < 0.05:
            flow.send(mt, mt - late, side=None, src=side)
        elif draw < 0.2:
            flow.send(mt, mt - late, "damage_taken", side, data={})
        else:
            flow.send(mt, mt - late, side=side)
        if index % 25 == 24:
            answered += 1
            flow.answer(mt + TICK_S, answered)
    flow.to(flow.duration_s)
    flow.close(("state", {"phase": "over"}))


def script_replay_clock(flow: Flow) -> None:
    """Un match complet, du lobby à la fin : voir `test_replay_same_clock_rule`."""
    write = flow.journal.write
    for phase in ("preflight", "starting", "contract", "lobby"):
        write("state", {"phase": phase})
    write("bad_line", {"offset": 12, "reason": "bad_json"}, "A")
    for side in ("A", "B"):
        write("event", flow.line(-9, "beat", side, data=BEAT), side)
        flow.probe(side)
        data = {"seq": len(flow.probes), "status": "applied", "spawned": 1}
        write("cmd_result", flow.line(-8, "cmd_result", side, data=data), side)
    withdrawn = {"atom": "damage_taken", "hook": "OnWeaponHitCharacter", "sides": ["B"]}
    write("atom_withdrawn", withdrawn)
    write("state", {"phase": "countdown"})
    flow.start()

    flow.to(0)
    # De `te`=0, mais reçu tick 0 clos : déjà en retard au tick 0,25.
    flow.send(0.25, 0)
    flow.to(4.75)
    # Même tick, même `t_ms` : le tri de `submit` l'emporte sur l'ordre de réception.
    flow.submit(5, side="B")
    flow.submit(5, side="A")
    flow.to(5)
    # Silence de 60 s : le lot vers B part à 20,25 et un `cmd_timeout` tombe sans intrant.
    flow.send(65)
    flow.send(66, kind="build", data={})
    # Retards : le kill de `te`=66,5 arrive à 68 et déclenche la série à sa date source.
    flow.send(68, 66.5)
    flow.send(70.25, 69)
    flow.to(79.75)
    flow.core.submit_state("B", "restarting")
    flow.core.submit_lost(6)
    flow.to(80)
    flow.send(85, side="B")
    flow.to(89.75)
    flow.core.submit_state("B", "up")
    flow.to(90)
    write("dup", {"src": "A", "boot": 1, "seq": 3}, "A", mt=flow.core.mt)
    # À 110, le cooldown est écoulé : seul `match_end` retient le lot de ce kill.
    flow.to(109.75)
    flow.submit(110)
    flow.core.submit_end(FORFEIT)
    flow.to(110)
    flow.close(("state", {"phase": "stopping"}), ("state", {"phase": "over"}))


def script_summary_known(flow: Flow) -> None:
    """12 commandes sur A en 2 minutes, 20 unités plafonnées, 3 `side` nuls de `src` A."""
    flow.start()
    for index in range(12):
        mt = index * 10
        # La latence vaut 0, 100, ou 200 pour la dernière : c'est le p95 de ces 12 valeurs.
        flow.send(mt, mt - (0 if index == 0 else 0.2 if index == 11 else 0.1), side="B")
        if index == 5:
            for extra in range(4):
                flow.send(55 + extra, side="B")
        if index % 4 == 0:
            flow.send(mt + 1, side=None, src="A")
    flow.send(130, kind="beat", side="A", data=BEAT)
    flow.to(flow.duration_s)
    flow.close()


def script_restart_records(flow: Flow) -> None:
    """AC64 : une commande sans résultat à 290, un lot en attente, une perte à 300."""
    flow.start()
    flow.send(290)
    flow.send(295)
    flow.to(299.75)
    flow.core.submit_lost(1)
    flow.to(flow.duration_s)
    flow.close()


def kill_rule_capped() -> dict:
    effect = {"kind": "spawn_pop", "n": 5, "distance": [30, 60], "warn_s": 0, "cap_per_min": 30}
    return {"id": "kill_spawn", "when": "atom(zombie_kill)", "effects": [effect]}


SCRIPTS = {
    "replay_1000": (script_replay_1000, lambda: json.loads(PRESET_PATH.read_text("utf-8")), None),
    "replay_clock": (
        script_replay_clock,
        lambda: make_table(KILL_RULE, SERIES_RULE),
        None,
    ),
    "summary_known": (
        script_summary_known,
        lambda: make_table(kill_rule_capped(), cooldown_s=10, threats=12, concurrent=8),
        180,
    ),
    # `duration_s` de la table plus court que le match : le rejeu doit lire celui de D15.
    "restart_records": (
        script_restart_records,
        lambda: make_table(KILL_RULE, cooldown_s=0, concurrent=1, duration_s=100),
        310,
    ),
}


def run_script(name: str, dir, table=None, runtime=None, catalog=None, duration_s=None) -> Path:
    script, make, default_duration = SCRIPTS[name]
    flow = Flow(
        dir,
        table or make(),
        runtime or load_runtime(),
        catalog or load_effects(),
        duration_s or default_duration,
    )
    script(flow)
    return flow.journal.path


def fixture(name: str) -> Path:
    return FIXTURES / f"{name}.jsonl"


def records_of(path: Path) -> list[dict]:
    return read_journal(path).records


def write_records(path: Path, records: list[dict]) -> Path:
    lines = [json.dumps(record, ensure_ascii=False) for record in records]
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    return path


def tampered(tmp_path, name: str, change) -> Path:
    """Copie la fixture `name` après `change`, qui reçoit la liste de ses enregistrements."""
    records = records_of(fixture(name))
    change(records)
    return write_records(tmp_path / "tampered.jsonl", records)


def without(records: list[dict], n: int) -> None:
    records[:] = [record for record in records if record["n"] != n]


def run(capsys, *argv) -> tuple[int, str]:
    code = replay.main([str(arg) for arg in argv])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def of_type(records: list[dict], type: str) -> list[dict]:
    return [record for record in records if record["type"] == type]


def sent(records: list[dict]) -> list[tuple]:
    return [
        (r["n"], r["mt"], r["side"], r["data"]["command"]["seq"], r["data"]["command"].get("n"))
        for r in of_type(records, "command")
    ]


@pytest.mark.parametrize("name", SCRIPTS)
def test_fixture_is_the_script_output(tmp_path, name):
    """Le flux vivant, sans le rejeu, redonne la fixture octet pour octet.

    Le script repart du `match_start` figé : ce test ne dépend pas de `runtime.json`.
    """
    start = records_of(fixture(name))[0]["data"]
    path = run_script(
        name, tmp_path, start["preset"], start["runtime"], start["effects"], start["duration_s"]
    )
    assert path.read_bytes() == fixture(name).read_bytes()


@pytest.mark.parametrize("enabled", [False, True])
def test_vehicle_kill_replays_with_the_match_rule(tmp_path, enabled):
    table = json.loads(PRESET_PATH.read_text("utf-8"))
    table["count_vehicle_kills"] = enabled
    flow = Flow(tmp_path, table, load_runtime(), load_effects(), duration_s=5)
    flow.start()
    flow.send(0.25, data={"in_vehicle": True, "origin": "duel"})
    flow.send(0.5, data={"in_vehicle": False, "origin": "world"})
    flow.to(flow.duration_s)
    flow.close()

    records = records_of(flow.journal.path)
    assert len(of_type(records, "event")) == 2
    expected = 2 if enabled else 1
    for lines in (records, replay.replay_records(records)):
        [end] = of_type(lines, "match_end")
        assert end["data"]["score"] == {"A": expected, "B": 0}
        assert len(of_type(lines, "command")) == expected


def test_replay_matches_and_detects_tamper(tmp_path, capsys):
    records = records_of(fixture("replay_1000"))
    events = of_type(records, "event")
    assert len(events) == 1000
    assert {event["data"]["src"] for event in events} == {"A", "B"}

    produced = replay.replay_records(records)
    journaled, replayed = of_type(records, "command"), of_type(produced, "command")
    assert len(journaled) == len(replayed) == 173
    for record, other in zip(journaled, replayed):
        assert record["data"] == other["data"]
        assert abs(record["mt"] - other["mt"]) <= TICK_S
    assert len(of_type(records, "late_event")) == len(of_type(produced, "late_event")) == 113

    code, output = run(capsys, fixture("replay_1000"))
    assert code == 0 and "rejeu identique" in output

    target = journaled[100]

    def alter(lines):
        lines[target["n"] - 1]["data"]["command"]["distance"] = [31, 60]

    code, output = run(capsys, tampered(tmp_path, "replay_1000", alter))
    assert code == 1 and f"n={target['n']} " in output

    # Une commande retirée en fin de journal : le rejeu en produit une de trop.
    code, output = run(capsys, tampered(tmp_path, "replay_clock", lambda r: without(r, 47)))
    assert code == 1 and "après n=46 " in output


@pytest.mark.parametrize("key", ["score", "winner", "outcome"])
def test_replay_checks_result_independently(key):
    records = records_of(fixture("summary_known"))
    end = records[-1]["data"]
    if key == "score":
        end["score"]["A"] = 999
    else:
        end["result"][key] = "A" if key == "winner" else "death"
    produced = replay.replay_records(records)
    assert key in replay.first_gap(records, produced)


def test_truncated_tail(tmp_path, capsys):
    whole = fixture("replay_clock").read_bytes()
    cut = tmp_path / "cut.jsonl"

    cut.write_bytes(whole[:-5])
    code, output = run(capsys, cut)
    assert code == 0 and "1 ligne ignorée" in output

    # Coupé au milieu du tick 90, puis sur `match_end` : le rejeu va plus loin que le
    # journal dans ce dernier tick, sans que ce soit un écart.
    lines = whole.splitlines(keepends=True)
    for n in (46, 47, 52):
        cut.write_bytes(b"".join(lines[: n - 1]) + lines[n - 1][:40])
        code, output = run(capsys, cut)
        assert code == 0 and "1 ligne ignorée" in output
        assert "rejeu partiel" in output
        assert len(read_journal(cut).records) == n - 1

    # Une troncature ne couvre que le dernier tick : un écart antérieur reste un écart.
    records = read_journal(cut).records
    without(records, 30)
    code, output = run(capsys, write_records(cut, records))
    assert code == 1 and "n=33 " in output

    # Une ligne écrite tick clos prouve que rien n'en manque : `dup` suit la commande
    # retirée, qui n'a donc pas pu être perdue par la coupure.
    records = [record for record in records_of(fixture("replay_clock")) if record["n"] <= 48]
    without(records, 47)
    code, output = run(capsys, write_records(cut, records))
    assert code == 1 and "après n=46 " in output and '"seq": 9' in output

    # Même preuve par une ligne du cœur : `rule_fired` s'écrit après le `late_event` retiré.
    records = [record for record in records_of(fixture("replay_clock")) if record["n"] <= 18]
    without(records, 17)
    code, output = run(capsys, write_records(cut, records))
    assert code == 1 and "late_event" in output and "absent du journal" in output

    cut.write_bytes(whole)
    code, output = run(capsys, cut)
    assert code == 0 and "ignorée" not in output


@pytest.mark.parametrize("name", ["replay_clock", "restart_records", "summary_known"])
def test_every_cut_replays(tmp_path, capsys, name):
    whole = fixture(name).read_bytes()
    cut = tmp_path / "cut.jsonl"
    lines = whole.splitlines(keepends=True)
    for n in range(2, len(lines) + 1):
        cut.write_bytes(b"".join(lines[: n - 1]) + lines[n - 1][:40])
        code, output = run(capsys, cut)
        assert code == 0 and "1 ligne ignorée" in output, f"coupe à n={n} : {output}"


def test_summary_values(capsys):
    code, output = run(capsys, "--summary", fixture("summary_known"))
    assert code == 0
    assert json.loads(output) == {
        "A": {
            "commands": 12,
            "commands_per_minute": [6, 6, 0],
            "units": 60,
            "units_per_minute": [30, 30, 0],
            "capped_units": 20,
            "null_side_events": 3,
            # Le `beat` de la minute 2 n'est pas une activité : A n'a joué qu'en minutes 0 et 1.
            "silent_minutes": 1,
            "latency_ms_p95": 200,
        },
        "B": {
            "commands": 0,
            "commands_per_minute": [0, 0, 0],
            "units": 0,
            "units_per_minute": [0, 0, 0],
            "capped_units": 0,
            "null_side_events": 0,
            "silent_minutes": 1,
            "latency_ms_p95": None,
        },
    }


def test_summary_counts_no_probe_and_keeps_stdout_json(tmp_path, capsys):
    summary = replay.summarize(records_of(fixture("replay_clock")))
    assert summary["A"]["commands"] + summary["B"]["commands"] == 7

    cut = tmp_path / "cut.jsonl"
    cut.write_bytes(fixture("summary_known").read_bytes()[:-5])
    assert replay.main(["--summary", str(cut)]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["A"]["commands"] == 12
    assert "1 ligne ignorée" in captured.err


def test_replay_uses_journaled_runtime(tmp_path, capsys, monkeypatch):
    runtime = {**load_runtime(), "max_units_per_command": 30, "cmd_result_timeout_s": 20}
    effect = {"kind": "spawn_pop", "n": 20, "distance": [30, 60], "warn_s": 6}
    rule = {"id": "kill_spawn", "when": "atom(zombie_kill)", "effects": [effect]}
    flow = Flow(tmp_path, make_table(rule, cooldown_s=0, concurrent=1), runtime, load_effects())
    flow.start()
    flow.to(4.75)
    flow.submit(5)
    flow.submit(5)
    flow.to(40)
    flow.core.submit_end(FORFEIT)
    flow.to(40.25)
    flow.close()

    records = records_of(flow.journal.path)
    assert [item[1:] for item in sent(records)] == [(5, "B", 1, 30), (25, "B", 2, 10)]
    start = records[0]["data"]["runtime"]
    assert (start["max_units_per_command"], start["cmd_result_timeout_s"]) == (30, 20)

    disk = tmp_path / "disk_runtime.json"
    disk.write_text(
        json.dumps({**load_runtime(), "max_units_per_command": 5, "cmd_result_timeout_s": 1}),
        encoding="utf-8",
    )
    monkeypatch.setattr(rules, "RUNTIME_PATH", disk)
    monkeypatch.setattr(rules, "EFFECTS_PATH", tmp_path / "absent.json")
    assert rules.load_runtime()["max_units_per_command"] == 5

    code, output = run(capsys, flow.journal.path)
    assert code == 0, output

    for name in ("runtime", "effects"):
        stripped = [dict(record) for record in records]
        stripped[0]["data"] = {k: v for k, v in records[0]["data"].items() if k != name}
        code, output = run(capsys, write_records(tmp_path / "stripped.jsonl", stripped))
        assert code == 1 and f"`{name}`" in output


def test_replay_applies_restart_records(tmp_path, capsys):
    records = records_of(fixture("restart_records"))
    start = records[0]["data"]
    assert start["preset"]["budget"]["concurrent_effects"] == 1
    assert start["runtime"]["cmd_result_timeout_s"] == 60
    assert [item[1:] for item in sent(records)] == [(290, "B", 1, 2), (300, "B", 2, 2)]
    lost = of_type(records, "lost_on_restart")
    assert [(r["n"], r["mt"], r["data"]) for r in lost] == [(8, 300, {"seq": 1})]
    assert of_type(records, "cmd_result") == []
    # Le lot part dans la passe qui traite la perte, juste après elle.
    assert records[8]["type"] == "command" and records[8]["n"] == 9

    produced = replay.replay_records(records)
    assert [(r["mt"], r["data"]["command"]["seq"]) for r in of_type(produced, "command")] == [
        (290, 1),
        (300, 2),
    ]
    code, output = run(capsys, fixture("restart_records"))
    assert code == 0, output

    code, output = run(capsys, tampered(tmp_path, "restart_records", lambda r: without(r, 8)))
    assert code == 1 and "n=9 " in output


def test_replay_same_clock_rule(tmp_path, capsys, monkeypatch):
    records = records_of(fixture("replay_clock"))

    running = next(r for r in records if r["data"].get("phase") == "running")
    assert (running["n"], running["mt"]) == (15, 0)
    assert all(r["mt"] is None for r in records[: running["n"] - 1])
    assert {"match_start", "state", "atom_withdrawn", "bad_line"} <= {
        r["type"] for r in records[: running["n"] - 1]
    }
    assert all((r["mt"] * 4) % 1 == 0 for r in records[running["n"] - 1 :])
    assert records[-3]["type"] == "match_end" and records[-3]["mt"] == 110
    assert records[-4]["type"] == "effect_dropped"

    # Sondes 1 et 2 ; 20,25 en plein silence ; 90 au retour de B, qui attendait depuis 85.
    assert [item[1:] for item in sent(records)] == [
        (None, "A", 1, 1),
        (None, "B", 2, 1),
        (0.25, "B", 3, 2),
        (5, "A", 4, 2),
        (20.25, "B", 5, 2),
        (65, "B", 6, 2),
        (85, "A", 7, 2),
        (90, "B", 8, 4),
        (90, "B", 9, 1),
    ]
    assert [(r["n"], r["mt"], r["data"]["te"]) for r in of_type(records, "late_event")] == [
        (17, 0.25, 0),
        (33, 68, 66.5),
        (37, 70.25, 69),
    ]
    same_tick = [r["data"]["src"] for r in of_type(records, "event") if r["mt"] == 5]
    assert same_tick == ["A", "B"]

    def no_clock(*args):
        raise AssertionError("horloge système lue pendant le rejeu")

    with monkeypatch.context() as patch:
        for name in ("time", "time_ns", "monotonic", "monotonic_ns", "perf_counter"):
            patch.setattr(time, name, no_clock)
        code = replay.main([str(fixture("replay_clock"))])
        produced = replay.replay_records(records)
    assert code == 0, capsys.readouterr().err

    def compared(lines):
        kept = [r for r in lines if r["type"] in ("command", "late_event") and r["mt"] is not None]
        return [(r["type"], r["mt"], r["data"]) for r in kept]

    assert compared(produced) == compared(records)

    def move(lines):
        assert lines[26]["n"] == 27 and lines[26]["type"] == "event"
        lines[26]["mt"] += TICK_S

    code, output = run(capsys, tampered(tmp_path, "replay_clock", move))
    assert code == 1 and "n=30 " in output

    def drop_t0(lines):
        del lines[14]["data"]["t0_ms"]

    code, output = run(capsys, tampered(tmp_path, "replay_clock", drop_t0))
    assert code == 1 and "`t0_ms`" in output


def test_module_reads_no_clock():
    tree = ast.parse(Path(replay.__file__).read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module)
    assert "json" in imported and "time" not in imported


def test_state_and_probes_are_inputs(tmp_path, capsys):
    # Sans `restarting`, le lot vers B n'attend plus le retour du serveur.
    code, output = run(capsys, tampered(tmp_path, "replay_clock", lambda r: without(r, 39)))
    assert code == 1 and "n=46 " in output

    # Sans les sondes, la première commande du moteur reprendrait le `seq` 1.
    def drop_probes(lines):
        without(lines, 8)
        without(lines, 11)

    code, output = run(capsys, tampered(tmp_path, "replay_clock", drop_probes))
    assert code == 1 and "n=19 " in output


def test_mt_off_grid_cites_n(tmp_path, capsys):
    for mt in (5.1, -0.25, "5"):

        def shift(lines, mt=mt):
            lines[20]["mt"] = mt

        code, output = run(capsys, tampered(tmp_path, "replay_clock", shift))
        assert code == 1 and "hors grille" in output and "n=21 " in output


def test_unusable_journals_give_code_1(tmp_path, capsys):
    empty = tmp_path / "empty.jsonl"
    empty.write_bytes(b"")
    code, output = run(capsys, empty)
    assert code == 1 and "`match_start`" in output

    code, output = run(capsys, tmp_path / "absent.jsonl")
    assert code == 1 and "journal illisible" in output

    def break_event(lines):
        del lines[15]["data"]["t_ms"]

    code, output = run(capsys, tampered(tmp_path, "replay_clock", break_event))
    assert code == 1 and "n=16 " in output

    def drop_duration(lines):
        del lines[0]["data"]["duration_s"]

    code, output = run(capsys, tampered(tmp_path, "replay_clock", drop_duration))
    assert code == 1 and "`duration_s`" in output


def test_lobby_only_journal_has_nothing_to_replay(tmp_path, capsys):
    records = [r for r in records_of(fixture("replay_clock")) if r["mt"] is None]
    code, output = run(capsys, write_records(tmp_path / "lobby.jsonl", records))
    assert code == 0, output


@pytest.mark.parametrize("honest", [True, False])
def test_seal_is_checked_even_without_a_single_tick(tmp_path, capsys, honest):
    """Journal annulé au décompte : rien à rejouer, mais la table scellée se contrôle."""
    records = [r for r in records_of(fixture("replay_clock")) if r["mt"] is None]
    sealed = rules_hash(records[0]["data"]["preset"]) if honest else "0" * 64
    n = records[-1]["n"] + 1
    records.append({"n": n, "type": "table_sealed", "mt": None, "data": {"rules_hash": sealed}})

    code, output = run(capsys, write_records(tmp_path / "countdown.jsonl", records))

    assert code == (0 if honest else 1), output
    assert honest or f"`table_sealed` à n={n}" in output


def test_command_line(tmp_path):
    def cli(*argv):
        command = [sys.executable, "-m", "service.replay", *map(str, argv)]
        return subprocess.run(command, cwd=ROOT, capture_output=True, text=True)

    assert cli(fixture("restart_records")).returncode == 0
    done = cli("--summary", fixture("summary_known"))
    assert done.returncode == 0 and json.loads(done.stdout)["A"]["capped_units"] == 20

    broken = tampered(tmp_path, "restart_records", lambda r: without(r, 8))
    done = cli(broken)
    assert done.returncode == 1 and "n=9 " in done.stderr


# Reviewed baseline-only oracle from two identical isolated captures of the fixed
# revision. This is literal data: capture never reads, refreshes or rewrites it.
PHASE4_ORACLE = json.loads(r'''
{
  "copies": {
    "absent": {
      "cli": {
        "exit_code": 1,
        "stderr": "journal illisible : [Errno 2] No such file or directory: 'absent.jsonl'\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 1,
        "stderr": "journal illisible : [Errno 2] No such file or directory: 'absent.jsonl'\n",
        "stdout": ""
      },
      "read_journal": {
        "error": "FileNotFoundError",
        "message": "[Errno 2] No such file or directory: 'absent.jsonl'"
      },
      "sha256": null
    },
    "closed_tick_gap": {
      "cli": {
        "exit_code": 1,
        "stderr": "premier écart après n=46 : {\"data\": {\"command\": {\"distance\": [40, 70], \"kind\": \"spawn_sprinter\", \"n\": 1, \"origin\": {\"boot\": 1, \"event_seq\": 7, \"rule\": \"series\"}, \"seq\": 9, \"v\": 1, \"warn_s\": 10}, \"latency_ms\": 23500}, \"mt\": 90.0, \"side\": \"B\", \"type\": \"command\"} absent du journal\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 4,\n    \"commands_per_minute\": [\n      2,\n      2\n    ],\n    \"units\": 10,\n    \"units_per_minute\": [\n      4,\n      6\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 23500\n  }\n}\n"
      },
      "first_gap": {
        "value": "premier écart après n=46 : {\"data\": {\"command\": {\"distance\": [40, 70], \"kind\": \"spawn_sprinter\", \"n\": 1, \"origin\": {\"boot\": 1, \"event_seq\": 7, \"rule\": \"series\"}, \"seq\": 9, \"v\": 1, \"warn_s\": 10}, \"latency_ms\": 23500}, \"mt\": 90.0, \"side\": \"B\", \"type\": \"command\"} absent du journal"
      },
      "read_journal": {
        "incomplete": false,
        "records": 47
      },
      "replay_records": {
        "records": 36,
        "sha256": "5edb5a091804451fc108789d6f8aa861a5b96b64a9383d07343ffc7c13d9b08a"
      },
      "sha256": "eb317798cf3ce4dd3fead12b81649d23532c59e1ede57f4395f12cd1268d90ad",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 4,
            "commands_per_minute": [2, 2],
            "latency_ms_p95": 23500,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 10,
            "units_per_minute": [4, 6]
          }
        }
      }
    },
    "closed_tick_late_gap": {
      "cli": {
        "exit_code": 1,
        "stderr": "premier écart après n=1 : {\"data\": {\"boot\": 1, \"mt\": 0.25, \"seq\": 3, \"te\": 0.0}, \"mt\": 0.25, \"side\": \"A\", \"type\": \"late_event\"} absent du journal\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 0,\n    \"commands_per_minute\": [\n      0\n    ],\n    \"units\": 0,\n    \"units_per_minute\": [\n      0\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": null\n  },\n  \"B\": {\n    \"commands\": 0,\n    \"commands_per_minute\": [\n      0\n    ],\n    \"units\": 0,\n    \"units_per_minute\": [\n      0\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 1,\n    \"latency_ms_p95\": null\n  }\n}\n"
      },
      "first_gap": {
        "value": "premier écart après n=1 : {\"data\": {\"boot\": 1, \"mt\": 0.25, \"seq\": 3, \"te\": 0.0}, \"mt\": 0.25, \"side\": \"A\", \"type\": \"late_event\"} absent du journal"
      },
      "read_journal": {
        "incomplete": false,
        "records": 17
      },
      "replay_records": {
        "records": 8,
        "sha256": "2d8258b3f154dfd654232b3f89905950c2b5eed022f7b86ad33d72c8a7f29db3"
      },
      "sha256": "31b945f21820775eb48fe187f5f667d871d1f2d4b5bf6db63cbf43c6c4242f96",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 0,
            "commands_per_minute": [0],
            "latency_ms_p95": null,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 0,
            "units_per_minute": [0]
          },
          "B": {
            "capped_units": 0,
            "commands": 0,
            "commands_per_minute": [0],
            "latency_ms_p95": null,
            "null_side_events": 0,
            "silent_minutes": 1,
            "units": 0,
            "units_per_minute": [0]
          }
        }
      }
    },
    "coordinator_command": {
      "cli": {
        "exit_code": 1,
        "stderr": "premier écart à n=13 : journal {\"data\": {\"command\": {\"distance\": [31, 60], \"kind\": \"spawn_pop\", \"n\": 2, \"origin\": {\"boot\": 1, \"event_seq\": 1, \"rule\": \"kill_spawn\"}, \"seq\": 1, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 0}, \"mt\": 1.0, \"side\": \"B\", \"type\": \"command\"}, rejeu {\"data\": {\"command\": {\"distance\": [30, 60], \"kind\": \"spawn_pop\", \"n\": 2, \"origin\": {\"boot\": 1, \"event_seq\": 1, \"rule\": \"kill_spawn\"}, \"seq\": 1, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 0}, \"mt\": 1.0, \"side\": \"B\", \"type\": \"command\"}\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 1,\n    \"commands_per_minute\": [\n      1\n    ],\n    \"units\": 2,\n    \"units_per_minute\": [\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 1,\n    \"commands_per_minute\": [\n      1\n    ],\n    \"units\": 2,\n    \"units_per_minute\": [\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  }\n}\n"
      },
      "first_gap": {
        "value": "premier écart à n=13 : journal {\"data\": {\"command\": {\"distance\": [31, 60], \"kind\": \"spawn_pop\", \"n\": 2, \"origin\": {\"boot\": 1, \"event_seq\": 1, \"rule\": \"kill_spawn\"}, \"seq\": 1, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 0}, \"mt\": 1.0, \"side\": \"B\", \"type\": \"command\"}, rejeu {\"data\": {\"command\": {\"distance\": [30, 60], \"kind\": \"spawn_pop\", \"n\": 2, \"origin\": {\"boot\": 1, \"event_seq\": 1, \"rule\": \"kill_spawn\"}, \"seq\": 1, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 0}, \"mt\": 1.0, \"side\": \"B\", \"type\": \"command\"}"
      },
      "read_journal": {
        "incomplete": false,
        "records": 19
      },
      "replay_records": {
        "records": 8,
        "sha256": "563477a2378373410343c6cbdaef0d7517936142796733a8dfe396882788e3ec"
      },
      "sha256": "50d4849c803a89f24a8adab25fa958b3f72381510db7d8fa7ad047e53269f131",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 1,
            "commands_per_minute": [1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 2,
            "units_per_minute": [2]
          },
          "B": {
            "capped_units": 0,
            "commands": 1,
            "commands_per_minute": [1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 2,
            "units_per_minute": [2]
          }
        }
      }
    },
    "cut_clock_46": {
      "cli": {
        "exit_code": 0,
        "stderr": "1 ligne ignorée : dernière ligne incomplète\n",
        "stdout": "rejeu identique : 8 enregistrements comparés\n"
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "1 ligne ignorée : dernière ligne incomplète\n",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 3,\n    \"commands_per_minute\": [\n      2,\n      1\n    ],\n    \"units\": 6,\n    \"units_per_minute\": [\n      4,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 15250\n  }\n}\n"
      },
      "first_gap": {
        "value": null
      },
      "read_journal": {
        "incomplete": true,
        "records": 45
      },
      "replay_records": {
        "records": 36,
        "sha256": "5edb5a091804451fc108789d6f8aa861a5b96b64a9383d07343ffc7c13d9b08a"
      },
      "sha256": "ffd9b81c27db17b55e42e083a293973260e010dd11cdc16fbea803bbcff1ae2c",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 3,
            "commands_per_minute": [2, 1],
            "latency_ms_p95": 15250,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 6,
            "units_per_minute": [4, 2]
          }
        }
      }
    },
    "cut_clock_47": {
      "cli": {
        "exit_code": 0,
        "stderr": "1 ligne ignorée : dernière ligne incomplète\n",
        "stdout": "rejeu identique : 9 enregistrements comparés\n"
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "1 ligne ignorée : dernière ligne incomplète\n",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 4,\n    \"commands_per_minute\": [\n      2,\n      2\n    ],\n    \"units\": 10,\n    \"units_per_minute\": [\n      4,\n      6\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 23500\n  }\n}\n"
      },
      "first_gap": {
        "value": null
      },
      "read_journal": {
        "incomplete": true,
        "records": 46
      },
      "replay_records": {
        "records": 36,
        "sha256": "5edb5a091804451fc108789d6f8aa861a5b96b64a9383d07343ffc7c13d9b08a"
      },
      "sha256": "41407cf48193d36d10181ab5ba9dc9a5438b45e163ddc71ad34056839d93d24e",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 4,
            "commands_per_minute": [2, 2],
            "latency_ms_p95": 23500,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 10,
            "units_per_minute": [4, 6]
          }
        }
      }
    },
    "cut_clock_52": {
      "cli": {
        "exit_code": 0,
        "stderr": "1 ligne ignorée : dernière ligne incomplète\n",
        "stdout": "rejeu identique : 10 enregistrements comparés\n"
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "1 ligne ignorée : dernière ligne incomplète\n",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 5,\n    \"commands_per_minute\": [\n      2,\n      3\n    ],\n    \"units\": 11,\n    \"units_per_minute\": [\n      4,\n      7\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 23500\n  }\n}\n"
      },
      "first_gap": {
        "value": null
      },
      "read_journal": {
        "incomplete": true,
        "records": 51
      },
      "replay_records": {
        "records": 39,
        "sha256": "a0c9326a8c7baaa5dc79e137360678a5ea7ae86ab320e6a8a434c81d5238b6fa"
      },
      "sha256": "1d31333b4e9e8cca9aa2caae97f5e5d6eaa39c09b6a565875003106f462ae3fb",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 5,
            "commands_per_minute": [2, 3],
            "latency_ms_p95": 23500,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 11,
            "units_per_minute": [4, 7]
          }
        }
      }
    },
    "distance": {
      "cli": {
        "exit_code": 1,
        "stderr": "premier écart à n=1680 : journal {\"data\": {\"command\": {\"distance\": [31, 60], \"items\": [{\"count\": 2, \"item\": \"Base.Bandage\"}, {\"count\": 1, \"item\": \"Base.Disinfectant\"}], \"kind\": \"supply_drop\", \"origin\": {\"boot\": 1, \"event_seq\": 270, \"rule\": \"hurt_supply\"}, \"seq\": 101, \"v\": 1, \"warn_s\": 3}, \"latency_ms\": 50000}, \"mt\": 746.0, \"side\": \"A\", \"type\": \"command\"}, rejeu {\"data\": {\"command\": {\"distance\": [25, 40], \"items\": [{\"count\": 2, \"item\": \"Base.Bandage\"}, {\"count\": 1, \"item\": \"Base.Disinfectant\"}], \"kind\": \"supply_drop\", \"origin\": {\"boot\": 1, \"event_seq\": 270, \"rule\": \"hurt_supply\"}, \"seq\": 101, \"v\": 1, \"warn_s\": 3}, \"latency_ms\": 50000}, \"mt\": 746.0, \"side\": \"A\", \"type\": \"command\"}\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 86,\n    \"commands_per_minute\": [\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      2,\n      0,\n      0,\n      0\n    ],\n    \"units\": 922,\n    \"units_per_minute\": [\n      16,\n      24,\n      57,\n      56,\n      35,\n      55,\n      52,\n      52,\n      52,\n      36,\n      55,\n      56,\n      36,\n      47,\n      23,\n      44,\n      48,\n      31,\n      59,\n      40,\n      32,\n      16,\n      0,\n      0,\n      0\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 32,\n    \"silent_minutes\": 4,\n    \"latency_ms_p95\": 58750\n  },\n  \"B\": {\n    \"commands\": 87,\n    \"commands_per_minute\": [\n      5,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      3,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      3,\n      0,\n      0,\n      0\n    ],\n    \"units\": 939,\n    \"units_per_minute\": [\n      21,\n      43,\n      51,\n      62,\n      29,\n      51,\n      38,\n      55,\n      33,\n      52,\n      30,\n      56,\n      44,\n      34,\n      52,\n      42,\n      40,\n      50,\n      50,\n      39,\n      60,\n      7,\n      0,\n      0,\n      0\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 24,\n    \"silent_minutes\": 4,\n    \"latency_ms_p95\": 59000\n  }\n}\n"
      },
      "first_gap": {
        "value": "premier écart à n=1680 : journal {\"data\": {\"command\": {\"distance\": [31, 60], \"items\": [{\"count\": 2, \"item\": \"Base.Bandage\"}, {\"count\": 1, \"item\": \"Base.Disinfectant\"}], \"kind\": \"supply_drop\", \"origin\": {\"boot\": 1, \"event_seq\": 270, \"rule\": \"hurt_supply\"}, \"seq\": 101, \"v\": 1, \"warn_s\": 3}, \"latency_ms\": 50000}, \"mt\": 746.0, \"side\": \"A\", \"type\": \"command\"}, rejeu {\"data\": {\"command\": {\"distance\": [25, 40], \"items\": [{\"count\": 2, \"item\": \"Base.Bandage\"}, {\"count\": 1, \"item\": \"Base.Disinfectant\"}], \"kind\": \"supply_drop\", \"origin\": {\"boot\": 1, \"event_seq\": 270, \"rule\": \"hurt_supply\"}, \"seq\": 101, \"v\": 1, \"warn_s\": 3}, \"latency_ms\": 50000}, \"mt\": 746.0, \"side\": \"A\", \"type\": \"command\"}"
      },
      "read_journal": {
        "incomplete": false,
        "records": 2829
      },
      "replay_records": {
        "records": 2826,
        "sha256": "a031b30d16447e4a1a152a109a82aff10ad61373b9d046fc23f76eeba93cd1ed"
      },
      "sha256": "3a80d9a59d5f413433808ffccdd1a8dd4633e6c34448c0eb50e1842b17a65d95",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 86,
            "commands_per_minute": [4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 2, 0, 0, 0],
            "latency_ms_p95": 58750,
            "null_side_events": 32,
            "silent_minutes": 4,
            "units": 922,
            "units_per_minute": [16, 24, 57, 56, 35, 55, 52, 52, 52, 36, 55, 56, 36, 47, 23, 44, 48, 31, 59, 40, 32, 16, 0, 0, 0]
          },
          "B": {
            "capped_units": 0,
            "commands": 87,
            "commands_per_minute": [5, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 3, 4, 4, 4, 4, 4, 4, 4, 3, 0, 0, 0],
            "latency_ms_p95": 59000,
            "null_side_events": 24,
            "silent_minutes": 4,
            "units": 939,
            "units_per_minute": [21, 43, 51, 62, 29, 51, 38, 55, 33, 52, 30, 56, 44, 34, 52, 42, 40, 50, 50, 39, 60, 7, 0, 0, 0]
          }
        }
      }
    },
    "earlier_gap_in_cut": {
      "cli": {
        "exit_code": 1,
        "stderr": "premier écart à n=33 : journal {\"data\": {\"boot\": 1, \"mt\": 68.0, \"seq\": 7, \"te\": 66.5}, \"mt\": 68.0, \"side\": \"A\", \"type\": \"late_event\"}, rejeu {\"data\": {\"command\": {\"distance\": [30, 60], \"kind\": \"spawn_pop\", \"n\": 2, \"origin\": {\"boot\": 1, \"event_seq\": 5, \"rule\": \"kill_spawn\"}, \"seq\": 6, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 0}, \"mt\": 65.0, \"side\": \"B\", \"type\": \"command\"}\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 4,\n    \"commands_per_minute\": [\n      2,\n      2\n    ],\n    \"units\": 9,\n    \"units_per_minute\": [\n      4,\n      5\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 23500\n  }\n}\n"
      },
      "first_gap": {
        "value": "premier écart à n=33 : journal {\"data\": {\"boot\": 1, \"mt\": 68.0, \"seq\": 7, \"te\": 66.5}, \"mt\": 68.0, \"side\": \"A\", \"type\": \"late_event\"}, rejeu {\"data\": {\"command\": {\"distance\": [30, 60], \"kind\": \"spawn_pop\", \"n\": 2, \"origin\": {\"boot\": 1, \"event_seq\": 5, \"rule\": \"kill_spawn\"}, \"seq\": 6, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 0}, \"mt\": 65.0, \"side\": \"B\", \"type\": \"command\"}"
      },
      "read_journal": {
        "incomplete": false,
        "records": 50
      },
      "replay_records": {
        "records": 39,
        "sha256": "a0c9326a8c7baaa5dc79e137360678a5ea7ae86ab320e6a8a434c81d5238b6fa"
      },
      "sha256": "fc0cbaea3a906fc2d719f905ec979b4ebc43f8bb92acdf9df7ca1a6ca95636b1",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 4,
            "commands_per_minute": [2, 2],
            "latency_ms_p95": 23500,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 9,
            "units_per_minute": [4, 5]
          }
        }
      }
    },
    "empty": {
      "cli": {
        "exit_code": 1,
        "stderr": "champ `match_start` manquant : premier enregistrement attendu\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 0,\n    \"commands_per_minute\": [],\n    \"units\": 0,\n    \"units_per_minute\": [],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": null\n  },\n  \"B\": {\n    \"commands\": 0,\n    \"commands_per_minute\": [],\n    \"units\": 0,\n    \"units_per_minute\": [],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": null\n  }\n}\n"
      },
      "read_journal": {
        "incomplete": false,
        "records": 0
      },
      "replay_records": {
        "error": "ReplayError",
        "message": "champ `match_start` manquant : premier enregistrement attendu"
      },
      "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 0,
            "commands_per_minute": [],
            "latency_ms_p95": null,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 0,
            "units_per_minute": []
          },
          "B": {
            "capped_units": 0,
            "commands": 0,
            "commands_per_minute": [],
            "latency_ms_p95": null,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 0,
            "units_per_minute": []
          }
        }
      }
    },
    "event_clock": {
      "cli": {
        "exit_code": 1,
        "stderr": "premier écart à n=30 : journal {\"data\": {\"command\": {\"distance\": [30, 60], \"kind\": \"spawn_pop\", \"n\": 2, \"origin\": {\"boot\": 1, \"event_seq\": 5, \"rule\": \"kill_spawn\"}, \"seq\": 6, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 0}, \"mt\": 65.0, \"side\": \"B\", \"type\": \"command\"}, rejeu {\"data\": {\"boot\": 1, \"mt\": 65.25, \"seq\": 5, \"te\": 65.0}, \"mt\": 65.25, \"side\": \"A\", \"type\": \"late_event\"}\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 5,\n    \"commands_per_minute\": [\n      2,\n      3\n    ],\n    \"units\": 11,\n    \"units_per_minute\": [\n      4,\n      7\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 23500\n  }\n}\n"
      },
      "first_gap": {
        "value": "premier écart à n=30 : journal {\"data\": {\"command\": {\"distance\": [30, 60], \"kind\": \"spawn_pop\", \"n\": 2, \"origin\": {\"boot\": 1, \"event_seq\": 5, \"rule\": \"kill_spawn\"}, \"seq\": 6, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 0}, \"mt\": 65.0, \"side\": \"B\", \"type\": \"command\"}, rejeu {\"data\": {\"boot\": 1, \"mt\": 65.25, \"seq\": 5, \"te\": 65.0}, \"mt\": 65.25, \"side\": \"A\", \"type\": \"late_event\"}"
      },
      "read_journal": {
        "incomplete": false,
        "records": 54
      },
      "replay_records": {
        "records": 41,
        "sha256": "7faf9aa8591711fc177178856d2a896f23c5a2a1c442a96ad21ee1a203d8eeaf"
      },
      "sha256": "1fef3129ded83b5700da9619caa3965aa59e3e07aff7303cb03d03551ed069e8",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 5,
            "commands_per_minute": [2, 3],
            "latency_ms_p95": 23500,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 11,
            "units_per_minute": [4, 7]
          }
        }
      }
    },
    "malformed": {
      "cli": {
        "exit_code": 1,
        "stderr": "journal illisible : ligne 2 du journal illisible\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 1,
        "stderr": "journal illisible : ligne 2 du journal illisible\n",
        "stdout": ""
      },
      "read_journal": {
        "error": "JournalError",
        "message": "ligne 2 du journal illisible"
      },
      "sha256": "a161ce17071cd294fb17fd6135540460747d12a98326da1a36b903ee35836323"
    },
    "missing_command": {
      "cli": {
        "exit_code": 1,
        "stderr": "premier écart après n=46 : {\"data\": {\"command\": {\"distance\": [40, 70], \"kind\": \"spawn_sprinter\", \"n\": 1, \"origin\": {\"boot\": 1, \"event_seq\": 7, \"rule\": \"series\"}, \"seq\": 9, \"v\": 1, \"warn_s\": 10}, \"latency_ms\": 23500}, \"mt\": 90.0, \"side\": \"B\", \"type\": \"command\"} absent du journal\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 4,\n    \"commands_per_minute\": [\n      2,\n      2\n    ],\n    \"units\": 10,\n    \"units_per_minute\": [\n      4,\n      6\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 23500\n  }\n}\n"
      },
      "first_gap": {
        "value": "premier écart après n=46 : {\"data\": {\"command\": {\"distance\": [40, 70], \"kind\": \"spawn_sprinter\", \"n\": 1, \"origin\": {\"boot\": 1, \"event_seq\": 7, \"rule\": \"series\"}, \"seq\": 9, \"v\": 1, \"warn_s\": 10}, \"latency_ms\": 23500}, \"mt\": 90.0, \"side\": \"B\", \"type\": \"command\"} absent du journal"
      },
      "read_journal": {
        "incomplete": false,
        "records": 53
      },
      "replay_records": {
        "records": 40,
        "sha256": "8d825f427f2126413d426887a6a565a3b8fb77733b44b8ecfe923e9fbbe44e98"
      },
      "sha256": "5932bf335a9f2f5c2e45b577da3e436f0a92c7e705caf2037a96050ee01e424a",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 4,
            "commands_per_minute": [2, 2],
            "latency_ms_p95": 23500,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 10,
            "units_per_minute": [4, 6]
          }
        }
      }
    },
    "missing_duration_s": {
      "cli": {
        "exit_code": 1,
        "stderr": "champ `duration_s` manquant dans `match_start`\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 5,\n    \"commands_per_minute\": [\n      2,\n      3\n    ],\n    \"units\": 11,\n    \"units_per_minute\": [\n      4,\n      7\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 23500\n  }\n}\n"
      },
      "read_journal": {
        "incomplete": false,
        "records": 54
      },
      "replay_records": {
        "error": "ReplayError",
        "message": "champ `duration_s` manquant dans `match_start`"
      },
      "sha256": "9037f9a224d663c99087093b5e30494a0d177d2eb492c4dd87aac019032b3379",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 5,
            "commands_per_minute": [2, 3],
            "latency_ms_p95": 23500,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 11,
            "units_per_minute": [4, 7]
          }
        }
      }
    },
    "missing_effects": {
      "cli": {
        "exit_code": 1,
        "stderr": "champ `effects` manquant dans `match_start`\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 5,\n    \"commands_per_minute\": [\n      2,\n      3\n    ],\n    \"units\": 11,\n    \"units_per_minute\": [\n      4,\n      7\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 23500\n  }\n}\n"
      },
      "read_journal": {
        "incomplete": false,
        "records": 54
      },
      "replay_records": {
        "error": "ReplayError",
        "message": "champ `effects` manquant dans `match_start`"
      },
      "sha256": "6b39d49f824775f5dad9dbcde02ff9c0cb6ab1d96af735f9999e0d2f7c06d0f0",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 5,
            "commands_per_minute": [2, 3],
            "latency_ms_p95": 23500,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 11,
            "units_per_minute": [4, 7]
          }
        }
      }
    },
    "missing_event_time": {
      "cli": {
        "exit_code": 1,
        "stderr": "`event` illisible à n=16 : missing_field: champ `t_ms` absent\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 5,\n    \"commands_per_minute\": [\n      2,\n      3\n    ],\n    \"units\": 11,\n    \"units_per_minute\": [\n      4,\n      7\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 23500\n  }\n}\n"
      },
      "read_journal": {
        "incomplete": false,
        "records": 54
      },
      "replay_records": {
        "error": "ReplayError",
        "message": "`event` illisible à n=16 : missing_field: champ `t_ms` absent"
      },
      "sha256": "29212076eb64e455c213114e5daf9264b58d1b6a293df041bd5a09a7c5fc30d1",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 5,
            "commands_per_minute": [2, 3],
            "latency_ms_p95": 23500,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 11,
            "units_per_minute": [4, 7]
          }
        }
      }
    },
    "missing_probes": {
      "cli": {
        "exit_code": 1,
        "stderr": "premier écart à n=19 : journal {\"data\": {\"command\": {\"distance\": [30, 60], \"kind\": \"spawn_pop\", \"n\": 2, \"origin\": {\"boot\": 1, \"event_seq\": 3, \"rule\": \"kill_spawn\"}, \"seq\": 3, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 250}, \"mt\": 0.25, \"side\": \"B\", \"type\": \"command\"}, rejeu {\"data\": {\"command\": {\"distance\": [30, 60], \"kind\": \"spawn_pop\", \"n\": 2, \"origin\": {\"boot\": 1, \"event_seq\": 3, \"rule\": \"kill_spawn\"}, \"seq\": 1, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 250}, \"mt\": 0.25, \"side\": \"B\", \"type\": \"command\"}\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 5,\n    \"commands_per_minute\": [\n      2,\n      3\n    ],\n    \"units\": 11,\n    \"units_per_minute\": [\n      4,\n      7\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 23500\n  }\n}\n"
      },
      "first_gap": {
        "value": "premier écart à n=19 : journal {\"data\": {\"command\": {\"distance\": [30, 60], \"kind\": \"spawn_pop\", \"n\": 2, \"origin\": {\"boot\": 1, \"event_seq\": 3, \"rule\": \"kill_spawn\"}, \"seq\": 3, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 250}, \"mt\": 0.25, \"side\": \"B\", \"type\": \"command\"}, rejeu {\"data\": {\"command\": {\"distance\": [30, 60], \"kind\": \"spawn_pop\", \"n\": 2, \"origin\": {\"boot\": 1, \"event_seq\": 3, \"rule\": \"kill_spawn\"}, \"seq\": 1, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 250}, \"mt\": 0.25, \"side\": \"B\", \"type\": \"command\"}"
      },
      "read_journal": {
        "incomplete": false,
        "records": 52
      },
      "replay_records": {
        "records": 41,
        "sha256": "c35321dbb5a08a5cb6e0305d6dd6bfc73ff3cdd1e9be5445d6181bf14f569eb0"
      },
      "sha256": "1aec5c230fe565959ab2ae8f5bce541833fb5eb08898a96fd43da74fd895f048",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 5,
            "commands_per_minute": [2, 3],
            "latency_ms_p95": 23500,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 11,
            "units_per_minute": [4, 7]
          }
        }
      }
    },
    "missing_restart": {
      "cli": {
        "exit_code": 1,
        "stderr": "premier écart à n=9 : {\"data\": {\"command\": {\"distance\": [30, 60], \"kind\": \"spawn_pop\", \"n\": 2, \"origin\": {\"boot\": 1, \"event_seq\": 2, \"rule\": \"kill_spawn\"}, \"seq\": 2, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 5000}, \"mt\": 300.0, \"side\": \"B\", \"type\": \"command\"} absent du rejeu\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 0,\n    \"commands_per_minute\": [\n      0,\n      0,\n      0,\n      0,\n      0,\n      0\n    ],\n    \"units\": 0,\n    \"units_per_minute\": [\n      0,\n      0,\n      0,\n      0,\n      0,\n      0\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 5,\n    \"latency_ms_p95\": null\n  },\n  \"B\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      0,\n      0,\n      0,\n      0,\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      0,\n      0,\n      0,\n      0,\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 6,\n    \"latency_ms_p95\": 5000\n  }\n}\n"
      },
      "first_gap": {
        "value": "premier écart à n=9 : {\"data\": {\"command\": {\"distance\": [30, 60], \"kind\": \"spawn_pop\", \"n\": 2, \"origin\": {\"boot\": 1, \"event_seq\": 2, \"rule\": \"kill_spawn\"}, \"seq\": 2, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 5000}, \"mt\": 300.0, \"side\": \"B\", \"type\": \"command\"} absent du rejeu"
      },
      "read_journal": {
        "incomplete": false,
        "records": 9
      },
      "replay_records": {
        "records": 7,
        "sha256": "a2c5848f5e18b903d554d6e22efcbd0ee774b626aec2ceeac107594d47b2539e"
      },
      "sha256": "67fccfac3564a0f833add4ee6f15c7a07ffa2a160d5a833b5893d8677b0527bf",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 0,
            "commands_per_minute": [0, 0, 0, 0, 0, 0],
            "latency_ms_p95": null,
            "null_side_events": 0,
            "silent_minutes": 5,
            "units": 0,
            "units_per_minute": [0, 0, 0, 0, 0, 0]
          },
          "B": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [0, 0, 0, 0, 1, 1],
            "latency_ms_p95": 5000,
            "null_side_events": 0,
            "silent_minutes": 6,
            "units": 4,
            "units_per_minute": [0, 0, 0, 0, 2, 2]
          }
        }
      }
    },
    "missing_runtime": {
      "cli": {
        "exit_code": 1,
        "stderr": "champ `runtime` manquant dans `match_start`\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 5,\n    \"commands_per_minute\": [\n      2,\n      3\n    ],\n    \"units\": 11,\n    \"units_per_minute\": [\n      4,\n      7\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 23500\n  }\n}\n"
      },
      "read_journal": {
        "incomplete": false,
        "records": 54
      },
      "replay_records": {
        "error": "ReplayError",
        "message": "champ `runtime` manquant dans `match_start`"
      },
      "sha256": "da7cefbd8d2021967cf6842259a685dba05dce803890e678fb87c7883a30d109",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 5,
            "commands_per_minute": [2, 3],
            "latency_ms_p95": 23500,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 11,
            "units_per_minute": [4, 7]
          }
        }
      }
    },
    "missing_server_state": {
      "cli": {
        "exit_code": 1,
        "stderr": "premier écart à n=46 : journal {\"data\": {\"command\": {\"distance\": [30, 60], \"kind\": \"spawn_pop\", \"n\": 4, \"origin\": {\"boot\": 1, \"event_seq\": 7, \"rule\": \"kill_spawn\"}, \"seq\": 8, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 23500}, \"mt\": 90.0, \"side\": \"B\", \"type\": \"command\"}, rejeu {\"data\": {\"command\": {\"distance\": [30, 60], \"kind\": \"spawn_pop\", \"n\": 4, \"origin\": {\"boot\": 1, \"event_seq\": 7, \"rule\": \"kill_spawn\"}, \"seq\": 8, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 18500}, \"mt\": 85.0, \"side\": \"B\", \"type\": \"command\"}\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 5,\n    \"commands_per_minute\": [\n      2,\n      3\n    ],\n    \"units\": 11,\n    \"units_per_minute\": [\n      4,\n      7\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 23500\n  }\n}\n"
      },
      "first_gap": {
        "value": "premier écart à n=46 : journal {\"data\": {\"command\": {\"distance\": [30, 60], \"kind\": \"spawn_pop\", \"n\": 4, \"origin\": {\"boot\": 1, \"event_seq\": 7, \"rule\": \"kill_spawn\"}, \"seq\": 8, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 23500}, \"mt\": 90.0, \"side\": \"B\", \"type\": \"command\"}, rejeu {\"data\": {\"command\": {\"distance\": [30, 60], \"kind\": \"spawn_pop\", \"n\": 4, \"origin\": {\"boot\": 1, \"event_seq\": 7, \"rule\": \"kill_spawn\"}, \"seq\": 8, \"v\": 1, \"warn_s\": 6}, \"latency_ms\": 18500}, \"mt\": 85.0, \"side\": \"B\", \"type\": \"command\"}"
      },
      "read_journal": {
        "incomplete": false,
        "records": 53
      },
      "replay_records": {
        "records": 39,
        "sha256": "1548f5c990412f5a19be684397633db915af63140aae8f357593d086bf38c92c"
      },
      "sha256": "72348befa32e22b0af3dfa6a7509948156bcc791844ca38e872ace20908dd77c",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 5,
            "commands_per_minute": [2, 3],
            "latency_ms_p95": 23500,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 11,
            "units_per_minute": [4, 7]
          }
        }
      }
    },
    "missing_t0": {
      "cli": {
        "exit_code": 1,
        "stderr": "champ `t0_ms` manquant : aucun `state` ne le porte\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 5,\n    \"commands_per_minute\": [\n      2,\n      3\n    ],\n    \"units\": 11,\n    \"units_per_minute\": [\n      4,\n      7\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 23500\n  }\n}\n"
      },
      "read_journal": {
        "incomplete": false,
        "records": 54
      },
      "replay_records": {
        "error": "ReplayError",
        "message": "champ `t0_ms` manquant : aucun `state` ne le porte"
      },
      "sha256": "981ed4ef5b0c85ba96f395a704ff836b667fc22374d6603f7b36406df045f24f",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 5,
            "commands_per_minute": [2, 3],
            "latency_ms_p95": 23500,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 11,
            "units_per_minute": [4, 7]
          }
        }
      }
    },
    "mt_fractional": {
      "cli": {
        "exit_code": 1,
        "stderr": "`mt` hors grille à n=21 : 5.1\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 5,\n    \"commands_per_minute\": [\n      2,\n      3\n    ],\n    \"units\": 11,\n    \"units_per_minute\": [\n      4,\n      7\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 23500\n  }\n}\n"
      },
      "read_journal": {
        "incomplete": false,
        "records": 54
      },
      "replay_records": {
        "error": "ReplayError",
        "message": "`mt` hors grille à n=21 : 5.1"
      },
      "sha256": "cbb9828f8398e5b19dcffdc8ed0974853c61c2f6705bbb7a3badbbd3c35451a2",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 5,
            "commands_per_minute": [2, 3],
            "latency_ms_p95": 23500,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 11,
            "units_per_minute": [4, 7]
          }
        }
      }
    },
    "mt_negative": {
      "cli": {
        "exit_code": 1,
        "stderr": "`mt` hors grille à n=21 : -0.25\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 5,\n    \"commands_per_minute\": [\n      2,\n      3\n    ],\n    \"units\": 11,\n    \"units_per_minute\": [\n      4,\n      7\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 23500\n  }\n}\n"
      },
      "read_journal": {
        "incomplete": false,
        "records": 54
      },
      "replay_records": {
        "error": "ReplayError",
        "message": "`mt` hors grille à n=21 : -0.25"
      },
      "sha256": "c249beb38ff8a6629a58535874a473c0428afefe8420774ecf8f06f541079fba",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 5,
            "commands_per_minute": [2, 3],
            "latency_ms_p95": 23500,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 11,
            "units_per_minute": [4, 7]
          }
        }
      }
    },
    "mt_string": {
      "cli": {
        "exit_code": 1,
        "stderr": "`mt` hors grille à n=21 : '5'\n",
        "stdout": ""
      },
      "cli_summary": {
        "exit_code": 1,
        "stderr": "enregistrement illisible, champ manquant : '>' not supported between instances of 'str' and 'float'\n",
        "stdout": ""
      },
      "read_journal": {
        "incomplete": false,
        "records": 54
      },
      "replay_records": {
        "error": "ReplayError",
        "message": "`mt` hors grille à n=21 : '5'"
      },
      "sha256": "4d453bcdfe803f0646c7c1b2157ada920cc5d2abfcc47f4545c2d304c71c45f5",
      "summarize": {
        "error": "ReplayError",
        "message": "enregistrement illisible, champ manquant : '>' not supported between instances of 'str' and 'float'"
      }
    },
    "tail_phase4_start_coordinator": {
      "cli": {
        "exit_code": 0,
        "stderr": "1 ligne ignorée : dernière ligne incomplète\n",
        "stdout": "rejeu identique : 2 enregistrements comparés\n"
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "1 ligne ignorée : dernière ligne incomplète\n",
        "stdout": "{\n  \"A\": {\n    \"commands\": 1,\n    \"commands_per_minute\": [\n      1\n    ],\n    \"units\": 2,\n    \"units_per_minute\": [\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 1,\n    \"commands_per_minute\": [\n      1\n    ],\n    \"units\": 2,\n    \"units_per_minute\": [\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  }\n}\n"
      },
      "first_gap": {
        "value": null
      },
      "read_journal": {
        "incomplete": true,
        "records": 18
      },
      "replay_records": {
        "records": 8,
        "sha256": "563477a2378373410343c6cbdaef0d7517936142796733a8dfe396882788e3ec"
      },
      "sha256": "8f5fe1448d9ef4182c0f87e259db93636e3eee338216d3f4bc15cff82ba0e1c6",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 1,
            "commands_per_minute": [1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 2,
            "units_per_minute": [2]
          },
          "B": {
            "capped_units": 0,
            "commands": 1,
            "commands_per_minute": [1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 2,
            "units_per_minute": [2]
          }
        }
      }
    },
    "tail_replay_1000": {
      "cli": {
        "exit_code": 0,
        "stderr": "1 ligne ignorée : dernière ligne incomplète\n",
        "stdout": "rejeu identique : 286 enregistrements comparés\n"
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "1 ligne ignorée : dernière ligne incomplète\n",
        "stdout": "{\n  \"A\": {\n    \"commands\": 86,\n    \"commands_per_minute\": [\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      2,\n      0,\n      0,\n      0\n    ],\n    \"units\": 922,\n    \"units_per_minute\": [\n      16,\n      24,\n      57,\n      56,\n      35,\n      55,\n      52,\n      52,\n      52,\n      36,\n      55,\n      56,\n      36,\n      47,\n      23,\n      44,\n      48,\n      31,\n      59,\n      40,\n      32,\n      16,\n      0,\n      0,\n      0\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 32,\n    \"silent_minutes\": 4,\n    \"latency_ms_p95\": 58750\n  },\n  \"B\": {\n    \"commands\": 87,\n    \"commands_per_minute\": [\n      5,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      3,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      3,\n      0,\n      0,\n      0\n    ],\n    \"units\": 939,\n    \"units_per_minute\": [\n      21,\n      43,\n      51,\n      62,\n      29,\n      51,\n      38,\n      55,\n      33,\n      52,\n      30,\n      56,\n      44,\n      34,\n      52,\n      42,\n      40,\n      50,\n      50,\n      39,\n      60,\n      7,\n      0,\n      0,\n      0\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 24,\n    \"silent_minutes\": 4,\n    \"latency_ms_p95\": 59000\n  }\n}\n"
      },
      "first_gap": {
        "value": null
      },
      "read_journal": {
        "incomplete": true,
        "records": 2828
      },
      "replay_records": {
        "records": 2826,
        "sha256": "a031b30d16447e4a1a152a109a82aff10ad61373b9d046fc23f76eeba93cd1ed"
      },
      "sha256": "709b358f6165bdfe54acacb904972a9ddcc56f964bf8dc4fb256c5fa51ff278f",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 86,
            "commands_per_minute": [4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 2, 0, 0, 0],
            "latency_ms_p95": 58750,
            "null_side_events": 32,
            "silent_minutes": 4,
            "units": 922,
            "units_per_minute": [16, 24, 57, 56, 35, 55, 52, 52, 52, 36, 55, 56, 36, 47, 23, 44, 48, 31, 59, 40, 32, 16, 0, 0, 0]
          },
          "B": {
            "capped_units": 0,
            "commands": 87,
            "commands_per_minute": [5, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 3, 4, 4, 4, 4, 4, 4, 4, 3, 0, 0, 0],
            "latency_ms_p95": 59000,
            "null_side_events": 24,
            "silent_minutes": 4,
            "units": 939,
            "units_per_minute": [21, 43, 51, 62, 29, 51, 38, 55, 33, 52, 30, 56, 44, 34, 52, 42, 40, 50, 50, 39, 60, 7, 0, 0, 0]
          }
        }
      }
    },
    "tail_replay_clock": {
      "cli": {
        "exit_code": 0,
        "stderr": "1 ligne ignorée : dernière ligne incomplète\n",
        "stdout": "rejeu identique : 10 enregistrements comparés\n"
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "1 ligne ignorée : dernière ligne incomplète\n",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 5,\n    \"commands_per_minute\": [\n      2,\n      3\n    ],\n    \"units\": 11,\n    \"units_per_minute\": [\n      4,\n      7\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 23500\n  }\n}\n"
      },
      "first_gap": {
        "value": null
      },
      "read_journal": {
        "incomplete": true,
        "records": 53
      },
      "replay_records": {
        "records": 40,
        "sha256": "8d825f427f2126413d426887a6a565a3b8fb77733b44b8ecfe923e9fbbe44e98"
      },
      "sha256": "c0937356014fd9ab38d7162c161da0a123342ef34b9a681cfce2e51846acde3a",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 5,
            "commands_per_minute": [2, 3],
            "latency_ms_p95": 23500,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 11,
            "units_per_minute": [4, 7]
          }
        }
      }
    },
    "tail_restart_records": {
      "cli": {
        "exit_code": 0,
        "stderr": "1 ligne ignorée : dernière ligne incomplète\n",
        "stdout": "rejeu identique : 2 enregistrements comparés\n"
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "1 ligne ignorée : dernière ligne incomplète\n",
        "stdout": "{\n  \"A\": {\n    \"commands\": 0,\n    \"commands_per_minute\": [\n      0,\n      0,\n      0,\n      0,\n      0\n    ],\n    \"units\": 0,\n    \"units_per_minute\": [\n      0,\n      0,\n      0,\n      0,\n      0\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 4,\n    \"latency_ms_p95\": null\n  },\n  \"B\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      0,\n      0,\n      0,\n      0,\n      2\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      0,\n      0,\n      0,\n      0,\n      4\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 5,\n    \"latency_ms_p95\": 5000\n  }\n}\n"
      },
      "first_gap": {
        "value": null
      },
      "read_journal": {
        "incomplete": true,
        "records": 9
      },
      "replay_records": {
        "records": 7,
        "sha256": "2073ab99d986606e9721031cb49f08c51f231a69e31982c515b08074d60860ac"
      },
      "sha256": "924abf4a2e4ecc1edfc2a7e3a89ca0db8b8cacaa2b2dd26d8e5d013a125faa78",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 0,
            "commands_per_minute": [0, 0, 0, 0, 0],
            "latency_ms_p95": null,
            "null_side_events": 0,
            "silent_minutes": 4,
            "units": 0,
            "units_per_minute": [0, 0, 0, 0, 0]
          },
          "B": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [0, 0, 0, 0, 2],
            "latency_ms_p95": 5000,
            "null_side_events": 0,
            "silent_minutes": 5,
            "units": 4,
            "units_per_minute": [0, 0, 0, 0, 4]
          }
        }
      }
    },
    "tail_summary_known": {
      "cli": {
        "exit_code": 0,
        "stderr": "1 ligne ignorée : dernière ligne incomplète\n",
        "stdout": "rejeu identique : 12 enregistrements comparés\n"
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "1 ligne ignorée : dernière ligne incomplète\n",
        "stdout": "{\n  \"A\": {\n    \"commands\": 12,\n    \"commands_per_minute\": [\n      6,\n      6,\n      0\n    ],\n    \"units\": 60,\n    \"units_per_minute\": [\n      30,\n      30,\n      0\n    ],\n    \"capped_units\": 20,\n    \"null_side_events\": 3,\n    \"silent_minutes\": 1,\n    \"latency_ms_p95\": 200\n  },\n  \"B\": {\n    \"commands\": 0,\n    \"commands_per_minute\": [\n      0,\n      0,\n      0\n    ],\n    \"units\": 0,\n    \"units_per_minute\": [\n      0,\n      0,\n      0\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 1,\n    \"latency_ms_p95\": null\n  }\n}\n"
      },
      "first_gap": {
        "value": null
      },
      "read_journal": {
        "incomplete": true,
        "records": 66
      },
      "replay_records": {
        "records": 64,
        "sha256": "8906445d0c1b7bd9226ecf9a411be94a38216aad9cd94b9000c1560e7b445d0d"
      },
      "sha256": "0655fd08ceff5096cb0e9c902b5e592d111fa96201e9491796ce061e90d57641",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 20,
            "commands": 12,
            "commands_per_minute": [6, 6, 0],
            "latency_ms_p95": 200,
            "null_side_events": 3,
            "silent_minutes": 1,
            "units": 60,
            "units_per_minute": [30, 30, 0]
          },
          "B": {
            "capped_units": 0,
            "commands": 0,
            "commands_per_minute": [0, 0, 0],
            "latency_ms_p95": null,
            "null_side_events": 0,
            "silent_minutes": 1,
            "units": 0,
            "units_per_minute": [0, 0, 0]
          }
        }
      }
    }
  },
  "fixtures": {
    "phase4_start_coordinator": {
      "cli": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "rejeu identique : 2 enregistrements comparés\n"
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 1,\n    \"commands_per_minute\": [\n      1\n    ],\n    \"units\": 2,\n    \"units_per_minute\": [\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 1,\n    \"commands_per_minute\": [\n      1\n    ],\n    \"units\": 2,\n    \"units_per_minute\": [\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  }\n}\n"
      },
      "first_gap": {
        "value": null
      },
      "read_journal": {
        "incomplete": false,
        "records": 19
      },
      "replay_records": {
        "commands": [
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 2, "origin": {"boot": 1, "event_seq": 1, "rule": "kill_spawn"}, "seq": 1, "v": 1, "warn_s": 6}, "latency_ms": 0}, "mt": 1.0, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 2, "origin": {"boot": 1, "event_seq": 2, "rule": "kill_spawn"}, "seq": 2, "v": 1, "warn_s": 6}, "latency_ms": 0}, "mt": 25.0, "side": "A", "type": "command"}
        ],
        "records": 8,
        "sha256": "563477a2378373410343c6cbdaef0d7517936142796733a8dfe396882788e3ec"
      },
      "sha256": "5a13997bcbddf560ae42b17bcdbcacfb3450740e82f013fd99945522d8d12e74",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 1,
            "commands_per_minute": [1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 2,
            "units_per_minute": [2]
          },
          "B": {
            "capped_units": 0,
            "commands": 1,
            "commands_per_minute": [1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 2,
            "units_per_minute": [2]
          }
        }
      }
    },
    "replay_1000": {
      "cli": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "rejeu identique : 286 enregistrements comparés\n"
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 86,\n    \"commands_per_minute\": [\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      2,\n      0,\n      0,\n      0\n    ],\n    \"units\": 922,\n    \"units_per_minute\": [\n      16,\n      24,\n      57,\n      56,\n      35,\n      55,\n      52,\n      52,\n      52,\n      36,\n      55,\n      56,\n      36,\n      47,\n      23,\n      44,\n      48,\n      31,\n      59,\n      40,\n      32,\n      16,\n      0,\n      0,\n      0\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 32,\n    \"silent_minutes\": 4,\n    \"latency_ms_p95\": 58750\n  },\n  \"B\": {\n    \"commands\": 87,\n    \"commands_per_minute\": [\n      5,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      3,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      4,\n      3,\n      0,\n      0,\n      0\n    ],\n    \"units\": 939,\n    \"units_per_minute\": [\n      21,\n      43,\n      51,\n      62,\n      29,\n      51,\n      38,\n      55,\n      33,\n      52,\n      30,\n      56,\n      44,\n      34,\n      52,\n      42,\n      40,\n      50,\n      50,\n      39,\n      60,\n      7,\n      0,\n      0,\n      0\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 24,\n    \"silent_minutes\": 4,\n    \"latency_ms_p95\": 59000\n  }\n}\n"
      },
      "first_gap": {
        "value": null
      },
      "read_journal": {
        "incomplete": false,
        "records": 2829
      },
      "replay_records": {
        "commands": [
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 2, "origin": {"boot": 1, "event_seq": 1, "rule": "kill_baseline"}, "seq": 1, "v": 1, "warn_s": 6}, "latency_ms": 0}, "mt": 2.25, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 2, "rule": "hurt_supply"}, "seq": 2, "v": 1, "warn_s": 3}, "latency_ms": 0}, "mt": 3.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 2, "origin": {"boot": 1, "event_seq": 3, "rule": "kill_baseline"}, "seq": 3, "v": 1, "warn_s": 6}, "latency_ms": 0}, "mt": 6.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 6, "rule": "hurt_supply"}, "seq": 4, "v": 1, "warn_s": 3}, "latency_ms": 1500}, "mt": 13.5, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 16, "origin": {"boot": 1, "event_seq": 2, "rule": "kill_baseline"}, "seq": 5, "v": 1, "warn_s": 6}, "latency_ms": 17500}, "mt": 22.25, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 3, "origin": {"boot": 1, "event_seq": 3, "rule": "kill_streak"}, "seq": 6, "v": 1, "warn_s": 10}, "latency_ms": 15000}, "mt": 22.25, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 4, "origin": {"boot": 1, "event_seq": 6, "rule": "kill_baseline"}, "seq": 7, "v": 1, "warn_s": 6}, "latency_ms": 7500}, "mt": 26.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 5, "rule": "hurt_supply"}, "seq": 8, "v": 1, "warn_s": 3}, "latency_ms": 19000}, "mt": 31.25, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 10, "origin": {"boot": 1, "event_seq": 8, "rule": "kill_baseline"}, "seq": 9, "v": 1, "warn_s": 6}, "latency_ms": 18750}, "mt": 46.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 30, "origin": {"boot": 1, "event_seq": 12, "rule": "kill_baseline"}, "seq": 10, "v": 1, "warn_s": 6}, "latency_ms": 40500}, "mt": 62.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 4, "origin": {"boot": 1, "event_seq": 8, "rule": "kill_streak"}, "seq": 11, "v": 1, "warn_s": 10}, "latency_ms": 38750}, "mt": 66.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 16, "origin": {"boot": 1, "event_seq": 16, "rule": "kill_baseline"}, "seq": 12, "v": 1, "warn_s": 6}, "latency_ms": 26250}, "mt": 73.5, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 8, "origin": {"boot": 1, "event_seq": 12, "rule": "kill_baseline"}, "seq": 13, "v": 1, "warn_s": 6}, "latency_ms": 60500}, "mt": 82.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 5, "origin": {"boot": 1, "event_seq": 14, "rule": "kill_streak"}, "seq": 14, "v": 1, "warn_s": 10}, "latency_ms": 56500}, "mt": 82.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 29, "rule": "hurt_supply"}, "seq": 15, "v": 1, "warn_s": 3}, "latency_ms": 20000}, "mt": 86.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 11, "rule": "hurt_supply"}, "seq": 16, "v": 1, "warn_s": 3}, "latency_ms": 56500}, "mt": 91.25, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 4, "origin": {"boot": 1, "event_seq": 30, "rule": "kill_streak"}, "seq": 17, "v": 1, "warn_s": 10}, "latency_ms": 35000}, "mt": 106.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 30, "origin": {"boot": 1, "event_seq": 33, "rule": "kill_baseline"}, "seq": 18, "v": 1, "warn_s": 6}, "latency_ms": 39000}, "mt": 122.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 30, "origin": {"boot": 1, "event_seq": 31, "rule": "kill_baseline"}, "seq": 19, "v": 1, "warn_s": 6}, "latency_ms": 51250}, "mt": 126.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 14, "origin": {"boot": 1, "event_seq": 33, "rule": "kill_baseline"}, "seq": 20, "v": 1, "warn_s": 6}, "latency_ms": 59000}, "mt": 142.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 7, "origin": {"boot": 1, "event_seq": 34, "rule": "kill_streak"}, "seq": 21, "v": 1, "warn_s": 10}, "latency_ms": 57750}, "mt": 142.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 20, "origin": {"boot": 1, "event_seq": 31, "rule": "kill_baseline"}, "seq": 22, "v": 1, "warn_s": 6}, "latency_ms": 71250}, "mt": 146.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 41, "rule": "hurt_supply"}, "seq": 23, "v": 1, "warn_s": 3}, "latency_ms": 50000}, "mt": 146.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 42, "rule": "hurt_supply"}, "seq": 24, "v": 1, "warn_s": 3}, "latency_ms": 46500}, "mt": 151.25, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 7, "origin": {"boot": 1, "event_seq": 47, "rule": "kill_streak"}, "seq": 25, "v": 1, "warn_s": 10}, "latency_ms": 48750}, "mt": 166.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 28, "origin": {"boot": 1, "event_seq": 60, "rule": "kill_baseline"}, "seq": 26, "v": 1, "warn_s": 6}, "latency_ms": 36500}, "mt": 182.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 24, "origin": {"boot": 1, "event_seq": 63, "rule": "kill_baseline"}, "seq": 27, "v": 1, "warn_s": 6}, "latency_ms": 37500}, "mt": 186.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 8, "origin": {"boot": 1, "event_seq": 61, "rule": "kill_streak"}, "seq": 28, "v": 1, "warn_s": 10}, "latency_ms": 53000}, "mt": 202.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 74, "rule": "hurt_supply"}, "seq": 29, "v": 1, "warn_s": 3}, "latency_ms": 34000}, "mt": 202.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 4, "origin": {"boot": 1, "event_seq": 75, "rule": "kill_streak"}, "seq": 30, "v": 1, "warn_s": 10}, "latency_ms": 36250}, "mt": 206.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 14, "origin": {"boot": 1, "event_seq": 80, "rule": "kill_baseline"}, "seq": 31, "v": 1, "warn_s": 6}, "latency_ms": 20250}, "mt": 206.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 26, "origin": {"boot": 1, "event_seq": 74, "rule": "kill_baseline"}, "seq": 32, "v": 1, "warn_s": 6}, "latency_ms": 26500}, "mt": 211.25, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 14, "origin": {"boot": 1, "event_seq": 88, "rule": "kill_baseline"}, "seq": 33, "v": 1, "warn_s": 6}, "latency_ms": 18750}, "mt": 226.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 3, "origin": {"boot": 1, "event_seq": 85, "rule": "kill_streak"}, "seq": 34, "v": 1, "warn_s": 10}, "latency_ms": 32750}, "mt": 242.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 3, "origin": {"boot": 1, "event_seq": 92, "rule": "kill_streak"}, "seq": 35, "v": 1, "warn_s": 10}, "latency_ms": 30000}, "mt": 246.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 90, "rule": "hurt_supply"}, "seq": 36, "v": 1, "warn_s": 3}, "latency_ms": 50500}, "mt": 262.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 24, "origin": {"boot": 1, "event_seq": 87, "rule": "kill_baseline"}, "seq": 37, "v": 1, "warn_s": 6}, "latency_ms": 47750}, "mt": 262.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 88, "rule": "hurt_supply"}, "seq": 38, "v": 1, "warn_s": 3}, "latency_ms": 46250}, "mt": 266.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 26, "origin": {"boot": 1, "event_seq": 99, "rule": "kill_baseline"}, "seq": 39, "v": 1, "warn_s": 6}, "latency_ms": 38750}, "mt": 266.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 2, "origin": {"boot": 1, "event_seq": 98, "rule": "kill_streak"}, "seq": 40, "v": 1, "warn_s": 10}, "latency_ms": 21750}, "mt": 271.25, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 6, "origin": {"boot": 1, "event_seq": 109, "rule": "kill_streak"}, "seq": 41, "v": 1, "warn_s": 10}, "latency_ms": 38750}, "mt": 286.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 26, "origin": {"boot": 1, "event_seq": 103, "rule": "kill_baseline"}, "seq": 42, "v": 1, "warn_s": 6}, "latency_ms": 36500}, "mt": 302.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 26, "origin": {"boot": 1, "event_seq": 120, "rule": "kill_baseline"}, "seq": 43, "v": 1, "warn_s": 6}, "latency_ms": 37500}, "mt": 306.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 7, "origin": {"boot": 1, "event_seq": 106, "rule": "kill_streak"}, "seq": 44, "v": 1, "warn_s": 10}, "latency_ms": 46500}, "mt": 322.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 18, "origin": {"boot": 1, "event_seq": 119, "rule": "kill_baseline"}, "seq": 45, "v": 1, "warn_s": 6}, "latency_ms": 19000}, "mt": 322.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 105, "rule": "hurt_supply"}, "seq": 46, "v": 1, "warn_s": 3}, "latency_ms": 52500}, "mt": 326.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 3, "origin": {"boot": 1, "event_seq": 133, "rule": "kill_streak"}, "seq": 47, "v": 1, "warn_s": 10}, "latency_ms": 25000}, "mt": 326.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 136, "rule": "hurt_supply"}, "seq": 48, "v": 1, "warn_s": 3}, "latency_ms": 20250}, "mt": 331.25, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 26, "origin": {"boot": 1, "event_seq": 134, "rule": "kill_baseline"}, "seq": 49, "v": 1, "warn_s": 6}, "latency_ms": 38750}, "mt": 346.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 24, "origin": {"boot": 1, "event_seq": 129, "rule": "kill_baseline"}, "seq": 50, "v": 1, "warn_s": 6}, "latency_ms": 39250}, "mt": 362.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 131, "rule": "hurt_supply"}, "seq": 51, "v": 1, "warn_s": 3}, "latency_ms": 38750}, "mt": 366.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 4, "origin": {"boot": 1, "event_seq": 130, "rule": "kill_streak"}, "seq": 52, "v": 1, "warn_s": 10}, "latency_ms": 58000}, "mt": 382.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 151, "rule": "hurt_supply"}, "seq": 53, "v": 1, "warn_s": 3}, "latency_ms": 35250}, "mt": 382.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 8, "origin": {"boot": 1, "event_seq": 144, "rule": "kill_streak"}, "seq": 54, "v": 1, "warn_s": 10}, "latency_ms": 52500}, "mt": 386.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 30, "origin": {"boot": 1, "event_seq": 152, "rule": "kill_baseline"}, "seq": 55, "v": 1, "warn_s": 6}, "latency_ms": 36250}, "mt": 386.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 10, "origin": {"boot": 1, "event_seq": 147, "rule": "kill_baseline"}, "seq": 56, "v": 1, "warn_s": 6}, "latency_ms": 25250}, "mt": 391.25, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 14, "origin": {"boot": 1, "event_seq": 152, "rule": "kill_baseline"}, "seq": 57, "v": 1, "warn_s": 6}, "latency_ms": 56250}, "mt": 406.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 170, "rule": "hurt_supply"}, "seq": 58, "v": 1, "warn_s": 3}, "latency_ms": 35250}, "mt": 422.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 4, "origin": {"boot": 1, "event_seq": 174, "rule": "kill_streak"}, "seq": 59, "v": 1, "warn_s": 10}, "latency_ms": 31250}, "mt": 426.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 30, "origin": {"boot": 1, "event_seq": 153, "rule": "kill_baseline"}, "seq": 60, "v": 1, "warn_s": 6}, "latency_ms": 50250}, "mt": 442.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 161, "rule": "hurt_supply"}, "seq": 61, "v": 1, "warn_s": 3}, "latency_ms": 38750}, "mt": 446.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 30, "origin": {"boot": 1, "event_seq": 179, "rule": "kill_baseline"}, "seq": 62, "v": 1, "warn_s": 6}, "latency_ms": 36250}, "mt": 446.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 18, "origin": {"boot": 1, "event_seq": 153, "rule": "kill_baseline"}, "seq": 63, "v": 1, "warn_s": 6}, "latency_ms": 70250}, "mt": 462.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 7, "origin": {"boot": 1, "event_seq": 155, "rule": "kill_streak"}, "seq": 64, "v": 1, "warn_s": 10}, "latency_ms": 66500}, "mt": 462.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 18, "origin": {"boot": 1, "event_seq": 179, "rule": "kill_baseline"}, "seq": 65, "v": 1, "warn_s": 6}, "latency_ms": 56250}, "mt": 466.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 188, "rule": "hurt_supply"}, "seq": 66, "v": 1, "warn_s": 3}, "latency_ms": 57750}, "mt": 482.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 8, "origin": {"boot": 1, "event_seq": 190, "rule": "kill_streak"}, "seq": 67, "v": 1, "warn_s": 10}, "latency_ms": 59000}, "mt": 486.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 26, "origin": {"boot": 1, "event_seq": 182, "rule": "kill_baseline"}, "seq": 68, "v": 1, "warn_s": 6}, "latency_ms": 36500}, "mt": 502.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 179, "rule": "hurt_supply"}, "seq": 69, "v": 1, "warn_s": 3}, "latency_ms": 50000}, "mt": 506.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 30, "origin": {"boot": 1, "event_seq": 206, "rule": "kill_baseline"}, "seq": 70, "v": 1, "warn_s": 6}, "latency_ms": 38750}, "mt": 506.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 7, "origin": {"boot": 1, "event_seq": 182, "rule": "kill_streak"}, "seq": 71, "v": 1, "warn_s": 10}, "latency_ms": 56500}, "mt": 522.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 224, "rule": "hurt_supply"}, "seq": 72, "v": 1, "warn_s": 3}, "latency_ms": 21500}, "mt": 522.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 14, "origin": {"boot": 1, "event_seq": 206, "rule": "kill_baseline"}, "seq": 73, "v": 1, "warn_s": 6}, "latency_ms": 58750}, "mt": 526.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 26, "origin": {"boot": 1, "event_seq": 195, "rule": "kill_baseline"}, "seq": 74, "v": 1, "warn_s": 6}, "latency_ms": 37750}, "mt": 542.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 7, "origin": {"boot": 1, "event_seq": 218, "rule": "kill_streak"}, "seq": 75, "v": 1, "warn_s": 10}, "latency_ms": 56250}, "mt": 546.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 4, "origin": {"boot": 1, "event_seq": 206, "rule": "kill_streak"}, "seq": 76, "v": 1, "warn_s": 10}, "latency_ms": 36750}, "mt": 562.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 196, "rule": "hurt_supply"}, "seq": 77, "v": 1, "warn_s": 3}, "latency_ms": 58750}, "mt": 566.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 24, "origin": {"boot": 1, "event_seq": 234, "rule": "kill_baseline"}, "seq": 78, "v": 1, "warn_s": 6}, "latency_ms": 35000}, "mt": 566.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 236, "rule": "hurt_supply"}, "seq": 79, "v": 1, "warn_s": 3}, "latency_ms": 50250}, "mt": 582.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 22, "origin": {"boot": 1, "event_seq": 212, "rule": "kill_baseline"}, "seq": 80, "v": 1, "warn_s": 6}, "latency_ms": 36500}, "mt": 582.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 5, "origin": {"boot": 1, "event_seq": 245, "rule": "kill_streak"}, "seq": 81, "v": 1, "warn_s": 10}, "latency_ms": 35000}, "mt": 586.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 2, "origin": {"boot": 1, "event_seq": 222, "rule": "kill_streak"}, "seq": 82, "v": 1, "warn_s": 10}, "latency_ms": 36500}, "mt": 602.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 30, "origin": {"boot": 1, "event_seq": 250, "rule": "kill_baseline"}, "seq": 83, "v": 1, "warn_s": 6}, "latency_ms": 36500}, "mt": 606.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 24, "origin": {"boot": 1, "event_seq": 228, "rule": "kill_baseline"}, "seq": 84, "v": 1, "warn_s": 6}, "latency_ms": 37750}, "mt": 622.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 18, "origin": {"boot": 1, "event_seq": 250, "rule": "kill_baseline"}, "seq": 85, "v": 1, "warn_s": 6}, "latency_ms": 56500}, "mt": 626.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 226, "rule": "hurt_supply"}, "seq": 86, "v": 1, "warn_s": 3}, "latency_ms": 51250}, "mt": 626.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 261, "rule": "hurt_supply"}, "seq": 87, "v": 1, "warn_s": 3}, "latency_ms": 54000}, "mt": 642.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 4, "origin": {"boot": 1, "event_seq": 235, "rule": "kill_streak"}, "seq": 88, "v": 1, "warn_s": 10}, "latency_ms": 32750}, "mt": 642.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 7, "origin": {"boot": 1, "event_seq": 264, "rule": "kill_streak"}, "seq": 89, "v": 1, "warn_s": 10}, "latency_ms": 51250}, "mt": 646.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 24, "origin": {"boot": 1, "event_seq": 242, "rule": "kill_baseline"}, "seq": 90, "v": 1, "warn_s": 6}, "latency_ms": 40500}, "mt": 662.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 30, "origin": {"boot": 1, "event_seq": 281, "rule": "kill_baseline"}, "seq": 91, "v": 1, "warn_s": 6}, "latency_ms": 37500}, "mt": 666.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 4, "origin": {"boot": 1, "event_seq": 248, "rule": "kill_streak"}, "seq": 92, "v": 1, "warn_s": 10}, "latency_ms": 39000}, "mt": 682.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 4, "origin": {"boot": 1, "event_seq": 292, "rule": "kill_streak"}, "seq": 93, "v": 1, "warn_s": 10}, "latency_ms": 32500}, "mt": 686.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 255, "rule": "hurt_supply"}, "seq": 94, "v": 1, "warn_s": 3}, "latency_ms": 23750}, "mt": 686.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 291, "rule": "hurt_supply"}, "seq": 95, "v": 1, "warn_s": 3}, "latency_ms": 50250}, "mt": 702.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 28, "origin": {"boot": 1, "event_seq": 256, "rule": "kill_baseline"}, "seq": 96, "v": 1, "warn_s": 6}, "latency_ms": 36500}, "mt": 702.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 22, "origin": {"boot": 1, "event_seq": 299, "rule": "kill_baseline"}, "seq": 97, "v": 1, "warn_s": 6}, "latency_ms": 39000}, "mt": 706.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 6, "origin": {"boot": 1, "event_seq": 266, "rule": "kill_streak"}, "seq": 98, "v": 1, "warn_s": 10}, "latency_ms": 36500}, "mt": 722.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 3, "origin": {"boot": 1, "event_seq": 308, "rule": "kill_streak"}, "seq": 99, "v": 1, "warn_s": 10}, "latency_ms": 35000}, "mt": 726.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 24, "origin": {"boot": 1, "event_seq": 273, "rule": "kill_baseline"}, "seq": 100, "v": 1, "warn_s": 6}, "latency_ms": 39000}, "mt": 742.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 270, "rule": "hurt_supply"}, "seq": 101, "v": 1, "warn_s": 3}, "latency_ms": 50000}, "mt": 746.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 28, "origin": {"boot": 1, "event_seq": 314, "rule": "kill_baseline"}, "seq": 102, "v": 1, "warn_s": 6}, "latency_ms": 33750}, "mt": 746.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 14, "origin": {"boot": 1, "event_seq": 292, "rule": "kill_baseline"}, "seq": 103, "v": 1, "warn_s": 6}, "latency_ms": 17750}, "mt": 762.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 329, "rule": "hurt_supply"}, "seq": 104, "v": 1, "warn_s": 3}, "latency_ms": 16750}, "mt": 762.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 5, "origin": {"boot": 1, "event_seq": 320, "rule": "kill_streak"}, "seq": 105, "v": 1, "warn_s": 10}, "latency_ms": 40250}, "mt": 766.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 4, "origin": {"boot": 1, "event_seq": 295, "rule": "kill_streak"}, "seq": 106, "v": 1, "warn_s": 10}, "latency_ms": 30250}, "mt": 782.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 293, "rule": "hurt_supply"}, "seq": 107, "v": 1, "warn_s": 3}, "latency_ms": 37500}, "mt": 786.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 335, "rule": "hurt_supply"}, "seq": 108, "v": 1, "warn_s": 3}, "latency_ms": 39000}, "mt": 802.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 30, "origin": {"boot": 1, "event_seq": 330, "rule": "kill_baseline"}, "seq": 109, "v": 1, "warn_s": 6}, "latency_ms": 56250}, "mt": 806.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 30, "origin": {"boot": 1, "event_seq": 301, "rule": "kill_baseline"}, "seq": 110, "v": 1, "warn_s": 6}, "latency_ms": 57750}, "mt": 822.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 12, "origin": {"boot": 1, "event_seq": 330, "rule": "kill_baseline"}, "seq": 111, "v": 1, "warn_s": 6}, "latency_ms": 76250}, "mt": 826.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 5, "origin": {"boot": 1, "event_seq": 338, "rule": "kill_streak"}, "seq": 112, "v": 1, "warn_s": 10}, "latency_ms": 50000}, "mt": 826.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 26, "origin": {"boot": 1, "event_seq": 301, "rule": "kill_baseline"}, "seq": 113, "v": 1, "warn_s": 6}, "latency_ms": 77750}, "mt": 842.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 8, "origin": {"boot": 1, "event_seq": 311, "rule": "kill_streak"}, "seq": 114, "v": 1, "warn_s": 10}, "latency_ms": 52750}, "mt": 842.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 313, "rule": "hurt_supply"}, "seq": 115, "v": 1, "warn_s": 3}, "latency_ms": 52500}, "mt": 846.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 354, "rule": "hurt_supply"}, "seq": 116, "v": 1, "warn_s": 3}, "latency_ms": 42750}, "mt": 862.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 18, "origin": {"boot": 1, "event_seq": 358, "rule": "kill_baseline"}, "seq": 117, "v": 1, "warn_s": 6}, "latency_ms": 36250}, "mt": 866.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 18, "origin": {"boot": 1, "event_seq": 342, "rule": "kill_baseline"}, "seq": 118, "v": 1, "warn_s": 6}, "latency_ms": 32750}, "mt": 882.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 5, "origin": {"boot": 1, "event_seq": 364, "rule": "kill_streak"}, "seq": 119, "v": 1, "warn_s": 10}, "latency_ms": 38750}, "mt": 886.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 349, "rule": "hurt_supply"}, "seq": 120, "v": 1, "warn_s": 3}, "latency_ms": 22500}, "mt": 886.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 4, "origin": {"boot": 1, "event_seq": 345, "rule": "kill_streak"}, "seq": 121, "v": 1, "warn_s": 10}, "latency_ms": 47750}, "mt": 902.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 8, "origin": {"boot": 1, "event_seq": 356, "rule": "kill_baseline"}, "seq": 122, "v": 1, "warn_s": 6}, "latency_ms": 16500}, "mt": 902.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 30, "origin": {"boot": 1, "event_seq": 372, "rule": "kill_baseline"}, "seq": 123, "v": 1, "warn_s": 6}, "latency_ms": 37500}, "mt": 906.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 384, "rule": "hurt_supply"}, "seq": 124, "v": 1, "warn_s": 3}, "latency_ms": 31500}, "mt": 922.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 8, "origin": {"boot": 1, "event_seq": 372, "rule": "kill_baseline"}, "seq": 125, "v": 1, "warn_s": 6}, "latency_ms": 57500}, "mt": 926.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 30, "origin": {"boot": 1, "event_seq": 362, "rule": "kill_baseline"}, "seq": 126, "v": 1, "warn_s": 6}, "latency_ms": 40500}, "mt": 942.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 357, "rule": "hurt_supply"}, "seq": 127, "v": 1, "warn_s": 3}, "latency_ms": 57500}, "mt": 946.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 6, "origin": {"boot": 1, "event_seq": 383, "rule": "kill_streak"}, "seq": 128, "v": 1, "warn_s": 10}, "latency_ms": 56250}, "mt": 946.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 7, "origin": {"boot": 1, "event_seq": 364, "rule": "kill_streak"}, "seq": 129, "v": 1, "warn_s": 10}, "latency_ms": 55250}, "mt": 962.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 396, "rule": "hurt_supply"}, "seq": 130, "v": 1, "warn_s": 3}, "latency_ms": 37750}, "mt": 962.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 30, "origin": {"boot": 1, "event_seq": 397, "rule": "kill_baseline"}, "seq": 131, "v": 1, "warn_s": 6}, "latency_ms": 37500}, "mt": 966.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 28, "origin": {"boot": 1, "event_seq": 381, "rule": "kill_baseline"}, "seq": 132, "v": 1, "warn_s": 6}, "latency_ms": 39000}, "mt": 982.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 12, "origin": {"boot": 1, "event_seq": 397, "rule": "kill_baseline"}, "seq": 133, "v": 1, "warn_s": 6}, "latency_ms": 57500}, "mt": 986.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 5, "origin": {"boot": 1, "event_seq": 388, "rule": "kill_streak"}, "seq": 134, "v": 1, "warn_s": 10}, "latency_ms": 35250}, "mt": 1002.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 6, "origin": {"boot": 1, "event_seq": 407, "rule": "kill_streak"}, "seq": 135, "v": 1, "warn_s": 10}, "latency_ms": 57500}, "mt": 1006.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 396, "rule": "hurt_supply"}, "seq": 136, "v": 1, "warn_s": 3}, "latency_ms": 22500}, "mt": 1006.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 30, "origin": {"boot": 1, "event_seq": 398, "rule": "kill_baseline"}, "seq": 137, "v": 1, "warn_s": 6}, "latency_ms": 36750}, "mt": 1022.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 14, "origin": {"boot": 1, "event_seq": 424, "rule": "kill_baseline"}, "seq": 138, "v": 1, "warn_s": 6}, "latency_ms": 37500}, "mt": 1026.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 14, "origin": {"boot": 1, "event_seq": 398, "rule": "kill_baseline"}, "seq": 139, "v": 1, "warn_s": 6}, "latency_ms": 56750}, "mt": 1042.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 425, "rule": "hurt_supply"}, "seq": 140, "v": 1, "warn_s": 3}, "latency_ms": 51500}, "mt": 1042.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 12, "origin": {"boot": 1, "event_seq": 438, "rule": "kill_baseline"}, "seq": 141, "v": 1, "warn_s": 6}, "latency_ms": 20250}, "mt": 1046.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 6, "origin": {"boot": 1, "event_seq": 407, "rule": "kill_streak"}, "seq": 142, "v": 1, "warn_s": 10}, "latency_ms": 52750}, "mt": 1062.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 417, "rule": "hurt_supply"}, "seq": 143, "v": 1, "warn_s": 3}, "latency_ms": 39000}, "mt": 1066.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 5, "origin": {"boot": 1, "event_seq": 439, "rule": "kill_streak"}, "seq": 144, "v": 1, "warn_s": 10}, "latency_ms": 36250}, "mt": 1066.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 28, "origin": {"boot": 1, "event_seq": 425, "rule": "kill_baseline"}, "seq": 145, "v": 1, "warn_s": 6}, "latency_ms": 36500}, "mt": 1082.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 26, "origin": {"boot": 1, "event_seq": 446, "rule": "kill_baseline"}, "seq": 146, "v": 1, "warn_s": 6}, "latency_ms": 39000}, "mt": 1086.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 4, "origin": {"boot": 1, "event_seq": 433, "rule": "kill_streak"}, "seq": 147, "v": 1, "warn_s": 10}, "latency_ms": 35250}, "mt": 1102.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 456, "rule": "hurt_supply"}, "seq": 148, "v": 1, "warn_s": 3}, "latency_ms": 31500}, "mt": 1102.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 3, "origin": {"boot": 1, "event_seq": 461, "rule": "kill_streak"}, "seq": 149, "v": 1, "warn_s": 10}, "latency_ms": 22500}, "mt": 1106.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 18, "origin": {"boot": 1, "event_seq": 442, "rule": "kill_baseline"}, "seq": 150, "v": 1, "warn_s": 6}, "latency_ms": 34000}, "mt": 1122.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 441, "rule": "hurt_supply"}, "seq": 151, "v": 1, "warn_s": 3}, "latency_ms": 40000}, "mt": 1126.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 30, "origin": {"boot": 1, "event_seq": 466, "rule": "kill_baseline"}, "seq": 152, "v": 1, "warn_s": 6}, "latency_ms": 31250}, "mt": 1126.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 5, "origin": {"boot": 1, "event_seq": 449, "rule": "kill_streak"}, "seq": 153, "v": 1, "warn_s": 10}, "latency_ms": 35250}, "mt": 1142.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 10, "origin": {"boot": 1, "event_seq": 466, "rule": "kill_baseline"}, "seq": 154, "v": 1, "warn_s": 6}, "latency_ms": 51250}, "mt": 1146.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 480, "rule": "hurt_supply"}, "seq": 155, "v": 1, "warn_s": 3}, "latency_ms": 40250}, "mt": 1162.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 30, "origin": {"boot": 1, "event_seq": 454, "rule": "kill_baseline"}, "seq": 156, "v": 1, "warn_s": 6}, "latency_ms": 39000}, "mt": 1162.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 6, "origin": {"boot": 1, "event_seq": 474, "rule": "kill_streak"}, "seq": 157, "v": 1, "warn_s": 10}, "latency_ms": 56250}, "mt": 1166.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 4, "origin": {"boot": 1, "event_seq": 467, "rule": "kill_streak"}, "seq": 158, "v": 1, "warn_s": 10}, "latency_ms": 34000}, "mt": 1182.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 457, "rule": "hurt_supply"}, "seq": 159, "v": 1, "warn_s": 3}, "latency_ms": 56250}, "mt": 1186.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 24, "origin": {"boot": 1, "event_seq": 489, "rule": "kill_baseline"}, "seq": 160, "v": 1, "warn_s": 6}, "latency_ms": 36250}, "mt": 1186.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 24, "origin": {"boot": 1, "event_seq": 472, "rule": "kill_baseline"}, "seq": 161, "v": 1, "warn_s": 6}, "latency_ms": 39000}, "mt": 1202.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 5, "origin": {"boot": 1, "event_seq": 497, "rule": "kill_streak"}, "seq": 162, "v": 1, "warn_s": 10}, "latency_ms": 37500}, "mt": 1206.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 4, "origin": {"boot": 1, "event_seq": 483, "rule": "kill_streak"}, "seq": 163, "v": 1, "warn_s": 10}, "latency_ms": 37750}, "mt": 1222.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 16, "origin": {"boot": 1, "event_seq": 491, "rule": "kill_baseline"}, "seq": 164, "v": 1, "warn_s": 6}, "latency_ms": 17750}, "mt": 1222.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 24, "origin": {"boot": 1, "event_seq": 505, "rule": "kill_baseline"}, "seq": 165, "v": 1, "warn_s": 6}, "latency_ms": 36250}, "mt": 1226.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 16, "origin": {"boot": 1, "event_seq": 501, "rule": "kill_baseline"}, "seq": 166, "v": 1, "warn_s": 6}, "latency_ms": 19000}, "mt": 1242.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 487, "rule": "hurt_supply"}, "seq": 167, "v": 1, "warn_s": 3}, "latency_ms": 51250}, "mt": 1246.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 3, "origin": {"boot": 1, "event_seq": 515, "rule": "kill_streak"}, "seq": 168, "v": 1, "warn_s": 10}, "latency_ms": 31250}, "mt": 1246.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 3, "origin": {"boot": 1, "event_seq": 503, "rule": "kill_streak"}, "seq": 169, "v": 1, "warn_s": 10}, "latency_ms": 38000}, "mt": 1262.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 16, "origin": {"boot": 1, "event_seq": 518, "rule": "kill_baseline"}, "seq": 170, "v": 1, "warn_s": 6}, "latency_ms": 38750}, "mt": 1266.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 524, "rule": "hurt_supply"}, "seq": 171, "v": 1, "warn_s": 3}, "latency_ms": 42750}, "mt": 1282.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 4, "origin": {"boot": 1, "event_seq": 509, "rule": "kill_baseline"}, "seq": 172, "v": 1, "warn_s": 6}, "latency_ms": 36500}, "mt": 1282.5, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [25, 40], "items": [{"count": 2, "item": "Base.Bandage"}, {"count": 1, "item": "Base.Disinfectant"}], "kind": "supply_drop", "origin": {"boot": 1, "event_seq": 511, "rule": "hurt_supply"}, "seq": 173, "v": 1, "warn_s": 3}, "latency_ms": 37500}, "mt": 1286.0, "side": "A", "type": "command"}
        ],
        "records": 2826,
        "sha256": "a031b30d16447e4a1a152a109a82aff10ad61373b9d046fc23f76eeba93cd1ed"
      },
      "sha256": "85b3e416db296d6b5aa41f993671afa296407aa8e61be19004a6f9ef5e41a401",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 86,
            "commands_per_minute": [4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 2, 0, 0, 0],
            "latency_ms_p95": 58750,
            "null_side_events": 32,
            "silent_minutes": 4,
            "units": 922,
            "units_per_minute": [16, 24, 57, 56, 35, 55, 52, 52, 52, 36, 55, 56, 36, 47, 23, 44, 48, 31, 59, 40, 32, 16, 0, 0, 0]
          },
          "B": {
            "capped_units": 0,
            "commands": 87,
            "commands_per_minute": [5, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 3, 4, 4, 4, 4, 4, 4, 4, 3, 0, 0, 0],
            "latency_ms_p95": 59000,
            "null_side_events": 24,
            "silent_minutes": 4,
            "units": 939,
            "units_per_minute": [21, 43, 51, 62, 29, 51, 38, 55, 33, 52, 30, 56, 44, 34, 52, 42, 40, 50, 50, 39, 60, 7, 0, 0, 0]
          }
        }
      }
    },
    "replay_clock": {
      "cli": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "rejeu identique : 10 enregistrements comparés\n"
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 0\n  },\n  \"B\": {\n    \"commands\": 5,\n    \"commands_per_minute\": [\n      2,\n      3\n    ],\n    \"units\": 11,\n    \"units_per_minute\": [\n      4,\n      7\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 0,\n    \"latency_ms_p95\": 23500\n  }\n}\n"
      },
      "first_gap": {
        "value": null
      },
      "read_journal": {
        "incomplete": false,
        "records": 54
      },
      "replay_records": {
        "commands": [
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 2, "origin": {"boot": 1, "event_seq": 3, "rule": "kill_spawn"}, "seq": 3, "v": 1, "warn_s": 6}, "latency_ms": 250}, "mt": 0.25, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 2, "origin": {"boot": 1, "event_seq": 3, "rule": "kill_spawn"}, "seq": 4, "v": 1, "warn_s": 6}, "latency_ms": 0}, "mt": 5.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 2, "origin": {"boot": 1, "event_seq": 4, "rule": "kill_spawn"}, "seq": 5, "v": 1, "warn_s": 6}, "latency_ms": 15250}, "mt": 20.25, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 2, "origin": {"boot": 1, "event_seq": 5, "rule": "kill_spawn"}, "seq": 6, "v": 1, "warn_s": 6}, "latency_ms": 0}, "mt": 65.0, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 2, "origin": {"boot": 1, "event_seq": 4, "rule": "kill_spawn"}, "seq": 7, "v": 1, "warn_s": 6}, "latency_ms": 0}, "mt": 85.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 4, "origin": {"boot": 1, "event_seq": 7, "rule": "kill_spawn"}, "seq": 8, "v": 1, "warn_s": 6}, "latency_ms": 23500}, "mt": 90.0, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [40, 70], "kind": "spawn_sprinter", "n": 1, "origin": {"boot": 1, "event_seq": 7, "rule": "series"}, "seq": 9, "v": 1, "warn_s": 10}, "latency_ms": 23500}, "mt": 90.0, "side": "B", "type": "command"}
        ],
        "records": 40,
        "sha256": "8d825f427f2126413d426887a6a565a3b8fb77733b44b8ecfe923e9fbbe44e98"
      },
      "sha256": "09bb16c452d182e5c1cdbfc1392b9f3b412d95f1b3ec7c82bf9315b227886e3e",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [1, 1],
            "latency_ms_p95": 0,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 4,
            "units_per_minute": [2, 2]
          },
          "B": {
            "capped_units": 0,
            "commands": 5,
            "commands_per_minute": [2, 3],
            "latency_ms_p95": 23500,
            "null_side_events": 0,
            "silent_minutes": 0,
            "units": 11,
            "units_per_minute": [4, 7]
          }
        }
      }
    },
    "restart_records": {
      "cli": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "rejeu identique : 2 enregistrements comparés\n"
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 0,\n    \"commands_per_minute\": [\n      0,\n      0,\n      0,\n      0,\n      0,\n      0\n    ],\n    \"units\": 0,\n    \"units_per_minute\": [\n      0,\n      0,\n      0,\n      0,\n      0,\n      0\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 5,\n    \"latency_ms_p95\": null\n  },\n  \"B\": {\n    \"commands\": 2,\n    \"commands_per_minute\": [\n      0,\n      0,\n      0,\n      0,\n      1,\n      1\n    ],\n    \"units\": 4,\n    \"units_per_minute\": [\n      0,\n      0,\n      0,\n      0,\n      2,\n      2\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 6,\n    \"latency_ms_p95\": 5000\n  }\n}\n"
      },
      "first_gap": {
        "value": null
      },
      "read_journal": {
        "incomplete": false,
        "records": 10
      },
      "replay_records": {
        "commands": [
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 2, "origin": {"boot": 1, "event_seq": 1, "rule": "kill_spawn"}, "seq": 1, "v": 1, "warn_s": 6}, "latency_ms": 0}, "mt": 290.0, "side": "B", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 2, "origin": {"boot": 1, "event_seq": 2, "rule": "kill_spawn"}, "seq": 2, "v": 1, "warn_s": 6}, "latency_ms": 5000}, "mt": 300.0, "side": "B", "type": "command"}
        ],
        "records": 8,
        "sha256": "88248a4203198a5c24c308fd2b34c0293ee0e02e8dcbc718148823a39575a43e"
      },
      "sha256": "32ea1fca3da79e1612985a605c48e06c151d9efe277de14f264380b007cfa9aa",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 0,
            "commands": 0,
            "commands_per_minute": [0, 0, 0, 0, 0, 0],
            "latency_ms_p95": null,
            "null_side_events": 0,
            "silent_minutes": 5,
            "units": 0,
            "units_per_minute": [0, 0, 0, 0, 0, 0]
          },
          "B": {
            "capped_units": 0,
            "commands": 2,
            "commands_per_minute": [0, 0, 0, 0, 1, 1],
            "latency_ms_p95": 5000,
            "null_side_events": 0,
            "silent_minutes": 6,
            "units": 4,
            "units_per_minute": [0, 0, 0, 0, 2, 2]
          }
        }
      }
    },
    "summary_known": {
      "cli": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "rejeu identique : 12 enregistrements comparés\n"
      },
      "cli_summary": {
        "exit_code": 0,
        "stderr": "",
        "stdout": "{\n  \"A\": {\n    \"commands\": 12,\n    \"commands_per_minute\": [\n      6,\n      6,\n      0\n    ],\n    \"units\": 60,\n    \"units_per_minute\": [\n      30,\n      30,\n      0\n    ],\n    \"capped_units\": 20,\n    \"null_side_events\": 3,\n    \"silent_minutes\": 1,\n    \"latency_ms_p95\": 200\n  },\n  \"B\": {\n    \"commands\": 0,\n    \"commands_per_minute\": [\n      0,\n      0,\n      0\n    ],\n    \"units\": 0,\n    \"units_per_minute\": [\n      0,\n      0,\n      0\n    ],\n    \"capped_units\": 0,\n    \"null_side_events\": 0,\n    \"silent_minutes\": 1,\n    \"latency_ms_p95\": null\n  }\n}\n"
      },
      "first_gap": {
        "value": null
      },
      "read_journal": {
        "incomplete": false,
        "records": 67
      },
      "replay_records": {
        "commands": [
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 5, "origin": {"boot": 1, "event_seq": 1, "rule": "kill_spawn"}, "seq": 1, "v": 1, "warn_s": 0}, "latency_ms": 0}, "mt": 0.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 5, "origin": {"boot": 1, "event_seq": 2, "rule": "kill_spawn"}, "seq": 2, "v": 1, "warn_s": 0}, "latency_ms": 100}, "mt": 10.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 5, "origin": {"boot": 1, "event_seq": 3, "rule": "kill_spawn"}, "seq": 3, "v": 1, "warn_s": 0}, "latency_ms": 100}, "mt": 20.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 5, "origin": {"boot": 1, "event_seq": 4, "rule": "kill_spawn"}, "seq": 4, "v": 1, "warn_s": 0}, "latency_ms": 100}, "mt": 30.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 5, "origin": {"boot": 1, "event_seq": 5, "rule": "kill_spawn"}, "seq": 5, "v": 1, "warn_s": 0}, "latency_ms": 100}, "mt": 40.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 5, "origin": {"boot": 1, "event_seq": 6, "rule": "kill_spawn"}, "seq": 6, "v": 1, "warn_s": 0}, "latency_ms": 100}, "mt": 50.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 5, "origin": {"boot": 1, "event_seq": 11, "rule": "kill_spawn"}, "seq": 7, "v": 1, "warn_s": 0}, "latency_ms": 100}, "mt": 60.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 5, "origin": {"boot": 1, "event_seq": 12, "rule": "kill_spawn"}, "seq": 8, "v": 1, "warn_s": 0}, "latency_ms": 100}, "mt": 70.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 5, "origin": {"boot": 1, "event_seq": 13, "rule": "kill_spawn"}, "seq": 9, "v": 1, "warn_s": 0}, "latency_ms": 100}, "mt": 80.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 5, "origin": {"boot": 1, "event_seq": 14, "rule": "kill_spawn"}, "seq": 10, "v": 1, "warn_s": 0}, "latency_ms": 100}, "mt": 90.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 5, "origin": {"boot": 1, "event_seq": 15, "rule": "kill_spawn"}, "seq": 11, "v": 1, "warn_s": 0}, "latency_ms": 100}, "mt": 100.0, "side": "A", "type": "command"},
          {"data": {"command": {"distance": [30, 60], "kind": "spawn_pop", "n": 5, "origin": {"boot": 1, "event_seq": 16, "rule": "kill_spawn"}, "seq": 12, "v": 1, "warn_s": 0}, "latency_ms": 200}, "mt": 110.0, "side": "A", "type": "command"}
        ],
        "records": 65,
        "sha256": "58aca83d82039ad66201126ffc0687ae7808ab8675a84ee629f413bcffbe18e4"
      },
      "sha256": "6f22f109507ed52255bdd0d4ef965daa3ba0922d2bfbd29009fc9eba91007055",
      "summarize": {
        "value": {
          "A": {
            "capped_units": 20,
            "commands": 12,
            "commands_per_minute": [6, 6, 0],
            "latency_ms_p95": 200,
            "null_side_events": 3,
            "silent_minutes": 1,
            "units": 60,
            "units_per_minute": [30, 30, 0]
          },
          "B": {
            "capped_units": 0,
            "commands": 0,
            "commands_per_minute": [0, 0, 0],
            "latency_ms_p95": null,
            "null_side_events": 0,
            "silent_minutes": 1,
            "units": 0,
            "units_per_minute": [0, 0, 0]
          }
        }
      }
    }
  },
  "imports": {
    "service.engine": {
      "path": "service/engine.py",
      "sha256": "29411cc84dff39dcb811f082731908ea87cf323c7ab8a59f5acd635735506b22"
    },
    "service.journal": {
      "path": "service/journal.py",
      "sha256": "d3dfa9444fa1afdd0266fe044f2edf88d62957ee75c9cca990b205c6cb575a99"
    },
    "service.replay": {
      "path": "service/replay.py",
      "sha256": "cf6baa692907c450e0bfb7ca134adef60d66a0a7b9b83fbdb8b4be6becbf9a75"
    },
    "service.rules": {
      "path": "service/rules.py",
      "sha256": "b90d5d929313996f0412ab9467c09d5ed1b8a6532d68a4f25e5f09d41b93d694"
    },
    "service.state": {
      "path": "service/state.py",
      "sha256": "987bd1184991de2ecfa80e1814589631124ef0e57677da5e34e451546ad7b4fa"
    },
    "test_phase4": {
      "path": "tests/test_phase4.py",
      "sha256": "ade6224044b837a5bb6f68614f1fc1908417c52a69b60bce7f74a9c6c44730d4"
    },
    "test_replay": {
      "path": "tests/test_replay.py",
      "sha256": "2d9706ff827b5e597c0147c17cef8d4bb3f54c0845feedd52653360b3c930144"
    }
  },
  "match_core_sha256": "f5dcab3955487cd68c3e5898871d3677122a495857a99f635b4d3acbd830d4a1",
  "revision": "aa8681f883b7e640a14388a164acd2dd0f1d6c5e"
}
''')


def with_partial_replay_notice(baseline):
    cli = baseline["cli"]
    return {**baseline, "cli": {**cli, "stdout": cli["stdout"].replace(
        "rejeu identique", "rejeu partiel")}}


def with_external_end_notice(baseline):
    cli = baseline["cli"]
    notice = "Fin imposée par le service, seul le score final est recalculé.\n"
    return {**baseline, "cli": {**cli, "stderr": cli["stderr"] + notice}}


def test_p13_preserved_baseline_is_literal_and_replayable(tmp_path, monkeypatch):
    def no_refresh(*args, **kwargs):
        pytest.fail("Replay comparisons must use the checked-in literal baseline oracle")

    monkeypatch.setattr(sys.modules[__name__], "capture_phase4_baseline", no_refresh)
    expected = PHASE4_ORACLE
    assert expected["revision"] == PHASE4_REVISION
    assert set(expected["fixtures"]) == {*SCRIPTS, "phase4_start_coordinator"}
    # La suspension des actions postérieures à une mort modifie le cœur.
    # L'oracle de phase 4 conserve l'empreinte originale et ses sorties.
    assert hashlib.sha256(inspect.getsource(MatchCore).encode()).hexdigest() == (
        "9c35271ff553929f32d7a2e18922a686743c46d70e48bb8d119ce6ced879ac14"
    )
    originals = {path: path.read_bytes() for path in FIXTURES.glob("*.jsonl")}
    for name in (*SCRIPTS, "phase4_start_coordinator"):
        path = fixture(name)
        baseline = expected["fixtures"][name]
        if name == "replay_clock":
            baseline = with_external_end_notice(baseline)
        if name == "phase4_start_coordinator":
            baseline = with_partial_replay_notice(baseline)
        assert replay_observation(path, ROOT) == baseline
        assert expected["fixtures"][name]["replay_records"]["commands"]
        assert expected["fixtures"][name]["first_gap"] == {"value": None}
    for name, content in compatibility_copies(FIXTURES).items():
        path = tmp_path / (name + ".jsonl")
        if content is not None:
            path.write_bytes(content)
        baseline = expected["copies"][name]
        if name == "tail_replay_clock":
            baseline = with_external_end_notice(baseline)
        if name in {"cut_clock_46", "cut_clock_47", "cut_clock_52", "tail_restart_records",
                    "tail_summary_known", "tail_phase4_start_coordinator"}:
            baseline = with_partial_replay_notice(baseline)
        assert replay_observation(path, ROOT, commands=False) == baseline
    assert set(compatibility_copies(FIXTURES)) == set(expected["copies"])
    assert {path: path.read_bytes() for path in originals} == originals


def test_p13_capture_is_reproducible_without_replacing_inputs():
    protected = [Path(__file__), ROOT / "service" / "rules.py",
                 *FIXTURES.glob("*.jsonl"), *(ROOT / "docs" / "campaigns" / "phase4").rglob("*")]
    before = {path: path.read_bytes() for path in protected if path.is_file()}
    captures = []
    # These are output directories supplied by the harness, not paths serialized in the oracle.
    with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
        for directory in (first, second):
            done = subprocess.run(
                [sys.executable, "tests/test_replay.py", "--capture-phase4-baseline",
                 "--output-dir", directory], cwd=ROOT, capture_output=True, encoding="utf-8",
                env={**os.environ, "PYTHONPATH": ".", "PYTHONUTF8": "1"}, timeout=180)
            assert done.returncode == 0, done.stderr
            assert done.stderr == ""
            assert directory not in done.stdout and str(ROOT) not in done.stdout
            oracle = json.loads(done.stdout)
            assert oracle == PHASE4_ORACLE
            path = Path(directory) / PHASE4_FIXTURE
            assert list(Path(directory).iterdir()) == [path]
            payload = path.read_bytes()
            assert payload == (FIXTURES / PHASE4_FIXTURE).read_bytes()
            assert hashlib.sha256(payload).hexdigest() == oracle["fixtures"]["phase4_start_coordinator"]["sha256"]
            captures.append((payload, oracle))
    assert captures[0] == captures[1]
    assert {path: path.read_bytes() for path in before} == before


def test_p13_preserved_coordinator_facts_and_secrets():
    path = FIXTURES / PHASE4_FIXTURE
    records = records_of(path)
    assert [r["n"] for r in records] == list(range(1, len(records) + 1))
    facts = [r for r in records if "start" in r["data"]]
    assert [r["data"]["start"] for r in facts] == [
        "ready", "timeout", "continue", "go", "timeout", "continue"]
    assert [(r["data"]["start"], r["data"]["phase"], r["data"]["missing"])
            for r in facts if "phase" in r["data"]] == [
        ("timeout", "readiness", ["B"]), ("continue", "readiness", ["B"]),
        ("timeout", "arrival", ["A", "B"]), ("continue", "arrival", ["A", "B"])]
    origin = records[0]["ts_ms"]
    assert [(r["ts_ms"] - origin) / 1000 for r in facts] == [10, 120, 120, 120, 240, 240]
    assert all(r["mt"] is None for r in facts)
    assert [r["ts_ms"] for r in records] == sorted(r["ts_ms"] for r in records)
    assert {r["side"] for r in of_type(records, "command")} == {"A", "B"}
    assert len(of_type(records, "cmd_result")) == 2
    for kind in ("INVITATION", "PASSWORD"):
        for side in ("A", "B"):
            assert path.read_bytes().count(f"P13-SYNTHETIC-{kind}-{side}".encode()) == 0


def test_p13_capture_refuses_existing_destination_before_reading_history(tmp_path, monkeypatch):
    path = tmp_path / PHASE4_FIXTURE
    path.write_bytes(b"preserved input\n")

    def forbidden(*args, **kwargs):
        pytest.fail("An existing capture must be refused before starting subprocesses")

    monkeypatch.setattr(subprocess, "run", forbidden)
    with pytest.raises(FileExistsError, match="Refusing to overwrite preserved fixture"):
        capture_phase4_baseline(tmp_path)
    assert path.read_bytes() == b"preserved input\n"


def test_p13_capture_cli_explains_existing_destination():
    preserved = (FIXTURES / PHASE4_FIXTURE).read_bytes()
    done = subprocess.run(
        [sys.executable, "tests/test_replay.py", "--capture-phase4-baseline"],
        cwd=ROOT, capture_output=True, encoding="utf-8",
        env={**os.environ, "PYTHONPATH": ".", "PYTHONUTF8": "1"}, timeout=30)
    assert done.returncode == 2
    assert done.stdout == ""
    assert "Refusing to overwrite preserved fixture" in done.stderr
    assert "--output-dir <new-directory>" in done.stderr
    assert "Traceback" not in done.stderr
    assert (FIXTURES / PHASE4_FIXTURE).read_bytes() == preserved


def test_p13_oracle_omits_temporary_paths_with_escaped_backslashes(tmp_path):
    # OSError quotes/escapes filenames, notably Windows paths. Exercise this on Linux too.
    path = tmp_path / "absent\\journal.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    observation = replay_observation(path, ROOT, commands=False)
    assert observation["read_journal"] == {
        "error": "FileNotFoundError",
        "message": f"[Errno 2] No such file or directory: {path.name!r}",
    }
    assert str(tmp_path) not in json.dumps(observation)


@pytest.mark.parametrize("error", [FileNotFoundError("git unavailable"),
                                  subprocess.CalledProcessError(128, "git")])
def test_p13_missing_history_has_no_checkout_fallback(tmp_path, monkeypatch, error):
    def unavailable(command, **kwargs):
        assert command == ["git", "archive", PHASE4_REVISION]
        assert kwargs["cwd"] == ROOT
        raise error

    monkeypatch.setattr(subprocess, "run", unavailable)
    with pytest.raises(RuntimeError, match=f"Required replay history unavailable: {PHASE4_REVISION}.*full-history checkout"):
        capture_phase4_baseline(tmp_path)
    assert list(tmp_path.iterdir()) == []


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture-phase4-baseline", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()
    if args.capture_phase4_baseline:
        try:
            oracle = capture_phase4_baseline(args.output_dir or FIXTURES)
        except FileExistsError as exc:
            parser.error(f"{exc}; use --output-dir <new-directory> to capture again")
        print(json.dumps(oracle, ensure_ascii=False, sort_keys=True, indent=2))
    else:
        if args.output_dir is not None:
            parser.error("--output-dir requires --capture-phase4-baseline")
        for script_name in SCRIPTS:
            with tempfile.TemporaryDirectory() as scratch:
                journal = run_script(script_name, scratch)
                fixture(script_name).write_bytes(journal.read_bytes())
