"""R6 : séquence, `fsync` de phase, dernière ligne coupée et champs interdits."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

import service.journal as journal_module
from service.journal import Journal, JournalError, read_journal
from service.protocol import parse_event
from service.rules import MatchCore, load_effects, load_runtime, load_table

T0_MS = 1793830000456
SECRET = "marqueur-secret"
PRESET_PATH = Path(journal_module.__file__).resolve().parent / "presets" / "duel_rapide.json"


class FakeClock:
    def __init__(self):
        self.now_ms = T0_MS

    def __call__(self):
        self.now_ms += 1
        return self.now_ms


@pytest.fixture
def journal(tmp_path):
    instance = Journal(tmp_path / "matches" / "m1", FakeClock())
    yield instance
    instance.close()


@pytest.fixture
def fsyncs(monkeypatch):
    """Compte les `fsync` du module sans dépendre du système de fichiers."""
    calls = []
    monkeypatch.setattr(journal_module.os, "fsync", calls.append)
    return calls


def raw_lines(journal):
    return journal.path.read_bytes().splitlines()


def test_sequenced_records(journal):
    """Match synthétique : un kill et un tick de fin, écrits comme `RealMatch` les écrira."""
    runtime = load_runtime()
    catalog = load_effects()
    raw = json.loads(PRESET_PATH.read_text(encoding="utf-8"))
    table = load_table(raw, catalog, runtime["limits"], PRESET_PATH.stem)
    duration_s = 5
    core = MatchCore(table, runtime, catalog, T0_MS, duration_s)
    kill = {
        "v": 1,
        "boot": 1,
        "seq": 1,
        "t_ms": T0_MS + 1000,
        "src": "A",
        "side": "A",
        "kind": "zombie_kill",
        "data": {"origin": "world"},
    }

    journal.write("match_start", {"preset": table, "duration_s": duration_s})
    journal.write("state", {"phase": "running", "t0_ms": T0_MS}, mt=0)
    core.submit_event(parse_event(kill, catalog))
    written = core.advance(T0_MS + duration_s * 1000)
    for record in written:
        journal.write(**record)

    records = read_journal(journal.path).records

    assert [record["n"] for record in records] == list(range(1, len(records) + 1))
    assert all(record["v"] == 1 and "type" in record for record in records)
    assert [record["ts_ms"] for record in records] == [
        T0_MS + i for i in range(1, len(records) + 1)
    ]
    assert {"match_start", "event", "rule_fired", "command", "match_end"} <= {
        record["type"] for record in records
    }


def test_line_format(journal):
    journal.write("match_start", {"match_id": "m1"})
    journal.write("event", {"kind": "é"}, side="A", mt=312.5)
    journal.write("state", {"phase": "running"}, mt=0)

    first, second, third = raw_lines(journal)

    assert first == (
        b'{"v":1,"n":1,"ts_ms":1793830000457,"mt":null,"type":"match_start",'
        b'"side":null,"data":{"match_id":"m1"}}'
    )
    assert json.loads(second)["mt"] == 312.5
    assert json.loads(second)["side"] == "A"
    assert json.loads(second)["data"] == {"kind": "é"}
    assert json.loads(third)["mt"] == 0


def test_write_returns_the_record(journal):
    record = journal.write("event", {"seq": 1}, side="B", mt=0.25)

    assert record == read_journal(journal.path).records[0]


def test_line_visible_before_close(journal):
    journal.write("event", {})

    assert len(raw_lines(journal)) == 1


def test_fsync_only_on_state(journal, fsyncs):
    journal.write("match_start", {})
    journal.write("event", {})
    assert fsyncs == []

    journal.write("state", {"phase": "running"})
    assert len(fsyncs) == 1

    journal.write("command", {})
    assert len(fsyncs) == 1


@pytest.mark.parametrize(
    "data",
    [
        {"password": SECRET},
        {"RCONPassword": SECRET},
        {"admin_password": SECRET},
        {"config": {"password": SECRET}},
        {"items": [{"nested": ({"password": SECRET},)}]},
    ],
)
def test_forbidden_field_refused(journal, data):
    with pytest.raises(JournalError) as caught:
        journal.write("match_start", data)

    assert SECRET not in str(caught.value)
    assert raw_lines(journal) == []


def test_refused_write_leaves_no_gap(journal):
    journal.write("event", {})
    with pytest.raises(JournalError):
        journal.write("event", {"password": "x"})
    with pytest.raises(ValueError):
        journal.write("event", {"bad": float("nan")})
    journal.write("event", {})

    assert [record["n"] for record in read_journal(journal.path).records] == [1, 2]


def test_second_journal_refused(journal):
    with pytest.raises(FileExistsError):
        Journal(journal.path.parent, FakeClock())


def test_n_exact_across_threads(journal):
    threads_count, writes = 8, 200

    def writer(side):
        for _ in range(writes):
            journal.write("event", {"pad": "x" * 64}, side=side)

    threads = [threading.Thread(target=writer, args=(str(i),)) for i in range(threads_count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    content = read_journal(journal.path)

    assert content.incomplete is None
    assert [record["n"] for record in content.records] == list(
        range(1, threads_count * writes + 1)
    )


def test_read_complete_journal(journal):
    journal.write("event", {})

    content = read_journal(journal.path)

    assert len(content.records) == 1
    assert content.incomplete is None


def test_read_empty_journal(journal):
    assert read_journal(journal.path) == ([], None)


def test_truncated_last_line(journal):
    journal.write("event", {"seq": 1})
    journal.write("event", {"seq": 2})
    raw = journal.path.read_bytes()
    journal.path.write_bytes(raw[:-10])

    content = read_journal(journal.path)

    assert [record["n"] for record in content.records] == [1]
    assert content.incomplete == raw[:-10].split(b"\n")[-1]


def test_cut_inside_multibyte_character(journal):
    journal.write("event", {"seq": 1})
    journal.write("event", {"w": "é"})
    raw = journal.path.read_bytes()
    cut = raw[: raw.index("é".encode()) + 1]
    journal.path.write_bytes(cut)

    content = read_journal(journal.path)

    assert len(content.records) == 1
    assert content.incomplete is not None


def test_last_line_without_newline_is_incomplete(journal):
    journal.write("event", {"seq": 1})
    journal.write("event", {"seq": 2})
    journal.path.write_bytes(journal.path.read_bytes()[:-1])

    content = read_journal(journal.path)

    assert len(content.records) == 1
    assert json.loads(content.incomplete)["n"] == 2


def test_unreadable_terminated_last_line_is_separated(journal):
    journal.write("event", {"seq": 1})
    with open(journal.path, "ab") as handle:
        handle.write(b'{"v":1,"n"\n')

    content = read_journal(journal.path)

    assert len(content.records) == 1
    assert content.incomplete == b'{"v":1,"n"'


def test_corrupt_middle_line_raises(journal):
    journal.write("event", {"seq": 1})
    journal.write("event", {"seq": 2})
    first, second = raw_lines(journal)
    journal.path.write_bytes(b"\n".join([first, b"{oops", second]) + b"\n")

    with pytest.raises(JournalError, match="ligne 2"):
        read_journal(journal.path)


def test_line_separator_inside_string_stays_one_record(journal):
    journal.write("event", {"w": "a b\u0085c"})

    assert read_journal(journal.path).records[0]["data"]["w"] == "a b\u0085c"


class TornFile:
    """Tient lieu du fichier : sa prochaine écriture s'arrête à la moitié de la ligne."""

    def __init__(self, file) -> None:
        self._file = file

    def __getattr__(self, name):
        return getattr(self._file, name)

    def write(self, line: bytes) -> int:
        return self._file.write(line[: len(line) // 2])


def test_torn_write_never_reaches_the_middle_of_the_journal(journal):
    journal.write("state", {"phase": "running"})
    healthy = journal._file
    journal._file = TornFile(healthy)
    with pytest.raises(OSError, match="écriture partielle"):
        journal.write("event", {"kind": "torn"})
    journal._file = healthy

    # La coupure reste lisible comme une dernière ligne incomplète, sans `n` consommé.
    assert read_journal(journal.path).incomplete

    journal.write("state", {"phase": "stopping"})
    content = read_journal(journal.path)
    assert content.incomplete is None
    assert [record["n"] for record in content.records] == [1, 2]
    assert [record["data"]["phase"] for record in content.records] == ["running", "stopping"]


@pytest.fixture
def lifecycle_engine(runtime, tmp_path):
    from types import SimpleNamespace

    from service.engine import Engine
    from test_phase4 import CoordinatorMatch

    wall = SimpleNamespace(now=1000.0)
    engine = Engine("mock", runtime=runtime)
    match = CoordinatorMatch(engine, tmp_path / "coordinator", wall)
    engine._match = match
    yield engine, match._journal
    match.close()


@pytest.mark.parametrize("termination", ["cancel", "error", "shutdown", "over", "rematch"])
def test_p5_invalidation_is_once_secret_free_and_preserves_history(
    lifecycle_engine, monkeypatch, termination
):
    from service.engine import ActionRefused

    engine, journal = lifecycle_engine
    engine._change_state(lambda current: setattr(current, "config", {
        "password": SECRET, "host_password": "host-" + SECRET
    }))
    engine._share_token = "token-" + SECRET
    engine._share_token_a = "token-A-" + SECRET
    monkeypatch.setattr(engine._match, "shutdown", lambda: True)
    engine._change_state(lambda current: setattr(current, "phase", "lobby"))
    old = engine.state.start.lobby_id
    engine._match.observe(A="legacy")
    engine.continue_start(old)  # Keep the genuine manual-bypass approval.
    # Expiry adds evidence without replacing or erasing that exceptional approval.
    mono = engine._monotonic()
    monkeypatch.setattr(engine, "_monotonic", lambda: mono)
    mono = engine._readiness_deadline
    waiting = engine.snapshot()["start"]
    assert waiting["deadline_expired"] and not waiting["timeout_latched"]
    assert waiting["timeout_missing"] == ["B"]
    engine.submit_ready("B", old)
    mono = engine._arrival_deadline
    waiting = engine.start_status("B", old)
    assert waiting["launch_authorized"] and waiting["deadline_expired"]
    assert waiting["timeout_missing"] == ["B"]
    assert [r["data"]["start"] for r in read_journal(journal.path).records] == [
        "bypass", "continue", "timeout", "ready", "go", "timeout"]
    engine._change_state(lambda current: setattr(current, "phase", "running"))
    assert engine.snapshot()["start"]["degraded_causes"] == [
        {"cause": "legacy_bypass", "side": "A"}
    ]
    history = read_journal(journal.path).records
    if termination == "cancel":
        assert engine.action("cancel")[0]
    elif termination == "error":
        engine._fail("failure")
    elif termination == "shutdown":
        assert engine.shutdown()
    elif termination == "over":
        engine._change_state(lambda current: setattr(current, "phase", "over"))
    else:
        # Exercise begin's defensive reset with live authority still present. The action's
        # terminal-phase admission is covered by the coordinator rematch tests.
        with monkeypatch.context() as patch:
            patch.setattr("threading.Thread.start", lambda self: None)
            with engine.lock:
                engine._begin(dict(engine.state.config), host_password="host-" + SECRET)
        engine._thread = None
    # Repeated cleanup/error/shutdown paths must neither erase evidence nor duplicate it.
    engine._cancel_state()
    engine._fail("cleanup failure")
    engine.shutdown()
    engine.snapshot()
    with pytest.raises(ActionRefused):
        engine.start_status("B", old)
    records = read_journal(journal.path).records
    assert records[:-1] == history
    assert records[-1]["data"] == {
        "start_invalidated": True, "lobby_id": old, "cause": termination
    }
    assert records[-1]["side"] is None
    assert [record["n"] for record in records] == list(range(1, len(records) + 1))
    assert SECRET not in journal.path.read_text(encoding="utf-8")
    assert engine.state.start.degraded_causes == []
    assert engine.state.start.go is engine.state.start.deadline is engine.state.start.remaining_s is None
    assert not engine.state.start.deadline_expired and engine.state.start.timeout_missing == []
    assert engine._readiness_deadline is engine._arrival_deadline is None
    assert not engine._go_delivered
    assert engine._local_prepared is engine._local_preparing is None
    assert engine._local_launch_go is engine._local_dispatching is engine._local_waiter is None


def test_p5_queued_evidence_keeps_its_original_lobby_and_journal(journal, runtime, monkeypatch, tmp_path):
    from types import SimpleNamespace

    from service.engine import Engine

    engine = Engine("mock", runtime=runtime)
    first_match = SimpleNamespace(
        _record_state=lambda data, side: journal.write("state", data, side=side)
    )
    engine._match = first_match
    engine._change_state(lambda current: setattr(current, "phase", "lobby"))
    old = engine.state.start.lobby_id
    next_journal = Journal(tmp_path / "next-match", FakeClock())
    try:
        with monkeypatch.context() as patch:
            patch.setattr(engine, "_flush_start_records", lambda **kwargs: None)
            engine.submit_ready("A", old)
            engine._cancel_state()
            engine._match = SimpleNamespace(
                _record_state=lambda data, side: next_journal.write("state", data, side=side)
            )
            engine._change_state(lambda current: setattr(current, "phase", "lobby"))
            new = engine.state.start.lobby_id
            engine.submit_ready("B", new)
        engine._flush_start_records(wait=True)
        first = read_journal(journal.path).records
        second = read_journal(next_journal.path).records
        assert [r["data"] for r in first] == [
            {"start": "ready", "lobby_id": old},
            {"start_invalidated": True, "lobby_id": old, "cause": "cancel"},
        ]
        assert [r["data"] for r in second] == [{"start": "ready", "lobby_id": new}]
        assert old != new
    finally:
        next_journal.close()


def test_p5_concurrent_termination_records_one_invalidation(lifecycle_engine, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    engine, journal = lifecycle_engine
    monkeypatch.setattr(engine._match, "shutdown", lambda: True)
    engine._match.enter_phase("lobby")
    old = engine.state.start.lobby_id
    engine.submit_ready("A", old)
    barrier = threading.Barrier(3)

    def terminate(operation):
        barrier.wait(timeout=5)
        operation()

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = [pool.submit(terminate, operation) for operation in (
            engine._cancel_state, lambda: engine._fail("failure"), engine.shutdown
        )]
        for result in results:
            result.result(timeout=5)
    engine._flush_start_records(wait=True)
    records = read_journal(journal.path).records
    invalidations = [r for r in records if r["data"].get("start_invalidated")]
    assert len(invalidations) == 1
    assert invalidations[0]["data"]["lobby_id"] == old
    assert invalidations[0]["data"]["cause"] in ("cancel", "error", "shutdown")
    assert any(r["data"].get("start") == "ready" and r["side"] == "A" for r in records)
    assert engine.state.start.lobby_id is None
    assert engine.state.start.go is None
