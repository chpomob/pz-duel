"""Phase 4 : configuration, projection publique et coordinateur readiness/go."""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier, Event
from types import MappingProxyType, SimpleNamespace

import pytest

from service import journal, upnp
from service.engine import ActionRefused, Engine, RealMatch
from service.journal import Journal, read_journal
from service.rules import TableError
from service.servers import Redactor
from service.state import MatchState
from test_rules import GO_DEFAULTS, GO_OVERRIDES, INVALID_GO_DURATIONS
from test_guest_launcher import observable_binary  # noqa: F401


@pytest.mark.parametrize("action", ["ready", "open_game", "simulate_join"])
def test_mock_ready_leaves_locks_available_to_continuation(runtime, monkeypatch, action):
    """A concurrent continuation must finish before the action takes _ready_lock."""
    from threading import Thread
    from doubles.waiting import WAIT_S

    engine = Engine("mock", runtime=runtime)
    engine._change_state(lambda current: setattr(current, "config", {"mode": "host"}))
    lobby = open_coordinator(engine)
    submit = engine.submit_ready
    workers, completed = [], []

    def continue_and_read():
        try:
            engine.continue_start(lobby)
        except ActionRefused:
            pass  # No decision is pending, but the operation still takes both locks.
        completed.append(engine.snapshot()["phase"])

    def concurrent_submit(side, identity, **kwargs):
        worker = Thread(target=continue_and_read, daemon=True)
        workers.append(worker)
        worker.start()
        worker.join(WAIT_S)
        assert not worker.is_alive()
        return submit(side, identity, **kwargs)

    monkeypatch.setattr(engine, "submit_ready", concurrent_submit)
    try:
        ok, message = engine.action(action)
        assert ok, message
        assert completed == ["lobby"]
        assert engine._mock_start_actions == {}
    finally:
        for worker in workers:
            worker.join(WAIT_S)


@pytest.mark.parametrize("action, method", [
    ("ready", "_open_game"), ("simulate_join", "_simulate_join"),
    ("continue_start", "_continue_start_action"),
])
def test_mock_action_does_not_cross_lobbies_during_admission(runtime, monkeypatch, action, method):
    engine = Engine("mock", runtime=runtime)
    engine._change_state(lambda current: setattr(current, "config", {"mode": "host"}))
    old_lobby = open_coordinator(engine)
    perform = getattr(engine, method)

    def replace_before_admission(admitted_lobby):
        with engine.lock:
            engine._open_start()
        return perform(admitted_lobby)

    monkeypatch.setattr(engine, method, replace_before_admission)
    assert engine.action(action) == (False, "lobby de démarrage indisponible")
    public = engine.snapshot()["start"]
    assert public["lobby_id"] != old_lobby
    assert public["explicit_ready"] == {"A": False, "B": False}
    assert engine._mock_participants == set()
    assert engine._mock_start_actions == {}


@pytest.mark.parametrize("coordinator", [("mock", "host")], indirect=True)
@pytest.mark.parametrize("action", ["ready", "open_game", "simulate_join", "continue_start"])
@pytest.mark.parametrize("writer_in_flight", [False, True])
def test_mock_admission_survives_pump_and_journal_wait(
    coordinator, monkeypatch, action, writer_in_flight,
):
    """The real mock pump keeps the lobby open even while Condition.wait releases its lock."""
    from queue import Queue
    from doubles.waiting import WAIT_S

    engine, wall, mono, path = coordinator
    engine._change_state(lambda current: current.config.update(duration_s=60))
    ticks, waits = Queue(), Queue()
    paused, resume, writing = Event(), Event(), Event()
    monkeypatch.setattr(engine, "_open_invite", lambda _: None)

    def sleep(seconds):
        waits.put(seconds)
        return ticks.get(timeout=WAIT_S)

    monkeypatch.setattr(engine, "_sleep", sleep)
    with ThreadPoolExecutor(3) as pool:
        pump = pool.submit(engine._phase_lobby)
        writer = None
        try:
            assert waits.get(timeout=WAIT_S) == engine.go_timing["go_poll_s"]
            lobby = engine.state.start.lobby_id
            if action == "continue_start":
                mono.now += engine.go_timing["go_timeout_s"]
                expired = engine.snapshot()["start"]
                assert expired["deadline_expired"] and not expired["timeout_latched"]
                assert expired["pending_decision"] is None
                engine._prepare_local(expired["lobby_id"])
                assert engine.action("simulate_join")[0]
                # Keep A unready so continuation exercises a real readiness force.
                assert engine.snapshot()["start"]["explicit_ready"] == {"A": False, "B": True}
            else:
                first = "ready" if action == "simulate_join" else "simulate_join"
                assert engine.action(first)[0]

            if writer_in_flight:
                record = engine._match._record_state

                def blocked_record(*args):
                    writing.set()
                    assert resume.wait(WAIT_S)
                    return record(*args)

                monkeypatch.setattr(engine._match, "_record_state", blocked_record)
                with engine.lock:
                    engine._queue_start_record("test_writer")
                writer = pool.submit(engine._flush_start_records)
                assert writing.wait(WAIT_S)
                wait = engine._start_written.wait

                def journal_wait(*args, **kwargs):
                    paused.set()
                    return wait(*args, **kwargs)

                monkeypatch.setattr(engine._start_written, "wait", journal_wait)
            else:
                method = "continue_start" if action == "continue_start" else "submit_ready"
                submit = getattr(engine, method)

                def pause_after_submit(*args, **kwargs):
                    result = submit(*args, **kwargs)
                    paused.set()
                    assert resume.wait(WAIT_S)
                    return result

                monkeypatch.setattr(engine, method, pause_after_submit)

            pending = pool.submit(engine.action, action)
            assert paused.wait(WAIT_S)
            # A complete pump pass may admit both arrivals, but must await the action
            # before entering countdown. Snapshot remains available during the fsync.
            ticks.put(True)
            assert waits.get(timeout=WAIT_S) == engine.go_timing["go_poll_s"]
            public = engine.snapshot()
            assert public["phase"] == "lobby"
            assert public["start"]["start_eligible"]
            assert public["start"]["connected"] == {"A": True, "B": True}
            assert not pending.done()
            resume.set()
            ok, message = pending.result(timeout=WAIT_S)
            assert ok, message
            assert engine._mock_start_actions == {}
            assert engine._mock_launched == {"A", "B"}
            ticks.put(True)
            assert waits.get(timeout=WAIT_S) == 1.0  # First countdown tick.
            assert engine.snapshot()["phase"] == "countdown"
            assert engine.state.start.lobby_id == lobby
            facts = start_records(path)
            before = ["timeout", "ready"] if action == "continue_start" else ["ready"]
            after = ["continue", "go"] if action == "continue_start" else ["ready", "go"]
            assert [r["data"]["start"] for r in facts] == (
                before + (["test_writer"] if writer_in_flight else []) + after)
            assert all(r["data"]["lobby_id"] == lobby for r in facts)
            if action == "continue_start":
                assert facts[0]["data"] == {
                    "start": "timeout", "lobby_id": lobby,
                    "phase": "readiness", "missing": ["A", "B"],
                }
                assert facts[-2]["data"] == {
                    "start": "continue", "lobby_id": lobby,
                    "cause": "timeout_continuation", "phase": "readiness", "missing": ["A"],
                }
        finally:
            resume.set()
            ticks.put(False)
            pump.result(timeout=WAIT_S)
            if writer is not None:
                writer.result(timeout=WAIT_S)


def initial_start() -> dict:
    return {
        "phase": "idle",
        "explicit_ready": {"A": False, "B": False},
        "implicit_ready": {"A": False, "B": False},
        "connected": {"A": False, "B": False},
        "go": None,
        "deadline": None,
        "remaining_s": None,
        "deadline_expired": False,
        "timeout_latched": False,
        "timeout_missing": [],
        "pending_decision": None,
        "degraded": False,
        "degraded_causes": [],
        "lobby_id": None,
        "go_poll_s": 1,
        "go_request_timeout_s": 5,
        "start_eligible": False,
    }


@pytest.mark.parametrize("mode", ["mock", "real"])
@pytest.mark.parametrize("key", GO_DEFAULTS)
@pytest.mark.parametrize("value", INVALID_GO_DURATIONS)
def test_engine_validates_injected_go_timing(runtime, mode, key, value, tmp_path):
    runtime[key] = value
    with pytest.raises(TableError, match=key):
        Engine(mode, runtime=MappingProxyType(runtime), matches_dir=tmp_path / "matches")
    assert not (tmp_path / "matches").exists()


@pytest.mark.parametrize("mode", ["mock", "real"])
@pytest.mark.parametrize("values", [{}, GO_OVERRIDES], ids=["defaults", "overrides"])
def test_engine_resolves_go_timing_without_mutating_runtime(runtime, mode, values):
    for key in GO_DEFAULTS:
        runtime.pop(key)
    runtime.update(values)
    before = json.dumps(runtime, sort_keys=True)
    engine = Engine(mode, runtime=MappingProxyType(runtime))
    assert engine.go_timing == (values or GO_DEFAULTS)
    assert json.dumps(runtime, sort_keys=True) == before
    assert engine.runtime["upnp"]["request_timeout_s"] == 3
    assert engine.runtime["managed_ini"]["PauseEmpty"] == "true"


@pytest.mark.parametrize("mode", ["mock", "real"])
def test_fresh_engine_publishes_initial_start_view(runtime, mode):
    engine = Engine(mode, runtime=runtime)
    before = engine.snapshot()
    assert before["start"] == initial_start()
    assert engine.snapshot() == before
    assert engine._thread is None
    assert engine._client is None


def test_fresh_match_state_has_independent_start_defaults():
    first, second = MatchState(), MatchState()
    assert first.to_dict()["start"] == second.to_dict()["start"] == initial_start()
    first.start.explicit_ready["A"] = True
    first.start.implicit_ready["B"] = True
    first.start.connected["A"] = True
    first.start.timeout_missing.append("B")
    first.start.degraded_causes.append({"side": "A", "cause": "legacy_bypass"})
    assert second.to_dict()["start"] == initial_start()


def test_start_projection_is_detached_from_mutable_state():
    match_state = MatchState()
    match_state.start.degraded_causes.append({"side": "B", "cause": "legacy_bypass"})
    public = match_state.to_dict()["start"]
    public["explicit_ready"]["A"] = True
    public["implicit_ready"]["B"] = True
    public["connected"]["A"] = True
    public["timeout_missing"].append("A")
    public["degraded_causes"][0]["cause"] = "changed"
    again = match_state.to_dict()["start"]
    assert again["explicit_ready"] == {"A": False, "B": False}
    assert again["implicit_ready"] == {"A": False, "B": False}
    assert again["connected"] == {"A": False, "B": False}
    assert again["timeout_missing"] == []
    assert again["degraded_causes"] == [{"side": "B", "cause": "legacy_bypass"}]


@pytest.mark.parametrize("phase", ["idle", "lobby", "countdown", "running", "over", "error"])
def test_start_view_is_side_neutral_and_preserves_password_filtering(phase):
    match_state = MatchState(phase=phase, config={"host_password": "host-secret", "pseudo": "host"})
    # Internal authority must never be picked up by indiscriminate object serialization.
    match_state.invitation_token = "invitation-secret"
    match_state.start.invitation_token = "start-secret"
    match_state.start.host_password = "opponent-secret"
    public = match_state.to_dict()
    assert public["start"] == initial_start()
    assert all(secret not in json.dumps(public) for secret in (
        "invitation-secret", "start-secret", "opponent-secret"
    ))
    assert public["config"] == (
        {"host_password": "host-secret", "pseudo": "host"} if phase == "lobby"
        else {"pseudo": "host"}
    )
    assert match_state.config["host_password"] == "host-secret"


# P2: exercise only the coordinator, with no match pump, listener or game client.
class CoordinatorMatch(RealMatch):
    """Only presence publication and the real journal writer; no servers or match pump."""

    def __init__(self, engine, directory, wall):
        self._journal = Journal(directory, lambda: wall.now * 1000)
        self._core = None
        self._boundary_inputs = None
        self._lost_lines = 0
        self.redactor = Redactor(())
        self._on_state = engine._change_state
        self.players = {"A": None, "B": None}
        self._failed_hooks = {}
        self.window = SimpleNamespace(closed=True, detail=lambda _: "coordinator only")

    def _capabilities(self):
        return {}

    @property
    def rules_hash(self):
        return "coordinator-only"

    def observe(self, **players):
        self.players = {**self.players, **players}
        self._publish(0)


@pytest.fixture
def start_timing(request):
    return getattr(request, "param", {})


@pytest.fixture(params=[("real", "host"), ("real", "referee"),
                        ("mock", "host"), ("mock", "referee")])
def coordinator(request, runtime, tmp_path, start_timing):
    runtime.update(start_timing)
    backend, play_mode = request.param
    wall = SimpleNamespace(now=1_000.0)
    mono = SimpleNamespace(now=10.0)
    engine = Engine(backend, runtime=runtime, clock=lambda: wall.now,
                    monotonic=lambda: mono.now,
                    client_launcher=lambda *a, **kw: pytest.fail("client launched"),
                    server_factory=lambda *a, **kw: pytest.fail("server launched"))
    engine._change_state(lambda current: setattr(current, "config", {
        "mode": play_mode, "host_password": "secret-A", "password": "secret-B", "code": "TEST"
    }))
    engine._share_token = "secret-token-B"
    engine._share_token_a = "secret-token-A"
    # Use the existing RealMatch journal writer, without preparing or starting a game.
    match = CoordinatorMatch(engine, tmp_path / "coordinator", wall)
    engine._match = match
    match.enter_phase("contract")
    yield engine, wall, mono, match._journal.path
    match.close()


def open_coordinator(engine):
    if engine._match is not None:
        engine._match.enter_phase("lobby")
    else:
        engine._change_state(lambda current: setattr(current, "phase", "lobby"))
    return engine.snapshot()["start"]["lobby_id"]


def start_records(path):
    return [line for line in read_journal(path).records if "start" in line["data"]]


@pytest.mark.parametrize("order", [("A", "B"), ("B", "A")])
def test_p2_both_readiness_orders_at_zero_connections(coordinator, order):
    engine, wall, mono, path = coordinator
    assert engine.snapshot()["start"]["phase"] == "idle"
    mono.now += 30
    wall.now += 30
    lobby = open_coordinator(engine)
    start = engine.snapshot()["start"]
    assert start["phase"] == "readiness"
    assert start["deadline"] == wall.now + engine.go_timing["go_timeout_s"]
    assert start["remaining_s"] == engine.go_timing["go_timeout_s"]
    assert start["go"] is None
    assert start["start_eligible"] is False
    assert start_records(path) == []

    for side in order:
        pending = engine.start_status(side, lobby)
        assert pending["side"] == side and pending["lobby_id"] == lobby
        assert pending["explicit_ready"] is False
        assert pending["launch_authorized"] is False and pending["go"] is None
    first = engine.submit_ready(order[0], lobby)
    assert first["explicit_ready"] is True
    assert first["phase"] == "readiness"
    assert first["launch_authorized"] is False and first["go"] is None
    mono.now += 7
    second = engine.submit_ready(order[1], lobby)
    assert second["phase"] == "arrival"
    assert second["launch_authorized"] is True and second["go"]
    assert second["remaining_s"] == engine.go_timing["go_timeout_s"]
    start = engine.snapshot()["start"]
    assert start["explicit_ready"] == {"A": True, "B": True}
    assert start["connected"] == start["implicit_ready"] == {"A": False, "B": False}
    assert start["start_eligible"] is False
    assert start["go"] == second["go"]
    assert [(r["data"]["start"], r["side"]) for r in start_records(path)] == [
        ("ready", order[0]), ("ready", order[1]), ("go", None)
    ]
    assert engine._client is None and engine._thread is None


def test_p2_duplicate_and_concurrent_readiness_publish_one_go(coordinator):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    count = 24
    barrier = Barrier(count)

    def ready(index):
        barrier.wait(timeout=5)
        return engine.submit_ready("A" if index % 2 else "B", lobby)

    with ThreadPoolExecutor(max_workers=count) as pool:
        results = list(pool.map(ready, range(count)))
    go = engine.snapshot()["start"]["go"]
    assert go and {r["go"] for r in results if r["go"]} == {go}
    before = path.read_bytes()
    for _ in range(20):
        for side in ("A", "B"):
            assert engine.submit_ready(side, lobby)["go"] == go
            assert engine.start_status(side, lobby)["go"] == go
        assert engine.snapshot()["start"]["go"] == go
    assert path.read_bytes() == before
    assert len(start_records(path)) == 3
    assert engine._client is None


@pytest.mark.parametrize("transition", ["first_ready", "second_ready", "go"])
def test_p2_state_reads_remain_available_during_start_fsync(coordinator, monkeypatch, transition):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    side = "A"
    if transition != "first_ready":
        engine.submit_ready("A", lobby)
        side = "B"
    syncing, release = Event(), Event()
    fsync = journal.os.fsync
    calls = 0

    def blocked_fsync(descriptor):
        nonlocal calls
        calls += 1
        if calls == (2 if transition == "go" else 1):
            syncing.set()
            assert release.wait(timeout=5)
        fsync(descriptor)

    monkeypatch.setattr(journal.os, "fsync", blocked_fsync)
    with ThreadPoolExecutor(max_workers=3) as pool:
        submitted = pool.submit(engine.submit_ready, side, lobby)
        try:
            assert syncing.wait(timeout=5)
            public = pool.submit(engine.snapshot).result(timeout=1)["start"]
            status = pool.submit(engine.start_status, side, lobby).result(timeout=1)
            assert public["explicit_ready"][side] is True
            assert status["explicit_ready"] is True
            assert public["phase"] == status["phase"] == (
                "readiness" if transition == "first_ready" else "arrival"
            )
            assert not submitted.done()
        finally:
            release.set()
        result = submitted.result(timeout=5)
    records = start_records(path)
    assert [(r["data"]["start"], r["side"]) for r in records] == (
        [("ready", "A")] if transition == "first_ready"
        else [("ready", "A"), ("ready", "B"), ("go", None)]
    )
    if transition != "first_ready":
        assert records[-1]["data"]["go"] == public["go"] == result["go"]


@pytest.mark.parametrize("side", ["A", "B"])
def test_p2_concurrent_readiness_for_one_side_stays_pending(coordinator, side):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    count = 12
    barrier = Barrier(count)

    def ready(_):
        barrier.wait(timeout=5)
        return engine.submit_ready(side, lobby)

    with ThreadPoolExecutor(max_workers=count) as pool:
        results = list(pool.map(ready, range(count)))
    for status in results:
        assert status["explicit_ready"] is True
        assert status["phase"] == "readiness"
        assert status["go"] is None and status["launch_authorized"] is False
    assert [(r["data"]["start"], r["side"]) for r in start_records(path)] == [
        ("ready", side)
    ]
    assert engine.snapshot()["start"]["explicit_ready"] == {
        "A": side == "A", "B": side == "B"
    }


def test_p2_presence_does_not_replace_explicit_readiness(coordinator):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine._match.observe(A="present-A", B="present-B")
    start = engine.snapshot()["start"]
    assert start["connected"] == {"A": True, "B": True}
    assert start["explicit_ready"] == {"A": False, "B": False}
    assert start["go"] is None and start["start_eligible"] is False
    engine.submit_ready("A", lobby)
    engine._match.observe(A=None)
    assert engine.snapshot()["start"]["explicit_ready"]["A"] is True
    engine.submit_ready("B", lobby)
    assert engine.snapshot()["start"]["start_eligible"] is False
    # Ces présences manuelles requièrent désormais chacune leur approbation.
    assert engine.continue_start(lobby)["go"] is None
    assert engine.continue_start(lobby)["go"]
    engine._match.observe(A="returned-A")
    assert engine.snapshot()["start"]["start_eligible"] is True
    assert [r["data"]["start"] for r in start_records(path)] == [
        "bypass", "bypass", "ready", "ready", "continue", "continue", "go"
    ]


@pytest.mark.parametrize("block", ["timeout", "bypass"])
def test_p2_pending_decision_prevents_go_even_with_two_ready(coordinator, block):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    if block == "timeout":
        mono.now += engine.go_timing["go_timeout_s"]
    else:
        engine._match.observe(A="manual-A")
    engine.submit_ready("A", lobby)
    status = engine.submit_ready("B", lobby)
    assert bool(status["go"]) is (block == "timeout")
    assert status["launch_authorized"] is (block == "timeout")
    assert status["timeout_latched"] is False
    assert engine.snapshot()["start"]["start_eligible"] is False
    assert [r["data"]["start"] for r in start_records(path)] == (
        ["timeout", "ready", "ready", "go"] if block == "timeout"
        else ["bypass", "ready", "ready"])
    if block == "bypass":
        assert status["pending_decision"] == {"cause": "legacy_bypass", "side": "A"}
        assert engine.continue_start(lobby)["go"]


def test_p2_status_is_consistent_detached_and_secret_free(coordinator):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    mono.now += 30
    wall.now += 300  # wall clock corrections cannot change the readiness budget
    public = engine.snapshot()["start"]
    for side in ("A", "B"):
        guest = engine.start_status(side, lobby)
        for key in ("phase", "go", "deadline", "remaining_s", "timeout_latched",
                    "timeout_missing", "pending_decision", "degraded", "degraded_causes",
                    "go_poll_s", "go_request_timeout_s"):
            assert guest[key] == public[key]
        assert guest["remaining_s"] == engine.go_timing["go_timeout_s"] - 30
        assert guest["explicit_ready"] is (side == "A")
        assert guest["implicit_ready"] is False and guest["connected"] is False
        assert all(secret not in json.dumps(guest) for secret in (
            "secret-A", "secret-B", "secret-token-A", "secret-token-B"
        ))
        assert "config" not in guest and "invite" not in guest
        guest["timeout_missing"].append("changed")
        guest["degraded_causes"].append({"cause": "changed"})
    assert engine.snapshot()["start"] == public
    assert len(start_records(path)) == 1


@pytest.mark.parametrize("side,lobby", [("C", "current"), ([], "current"),
                                        ("A", "wrong"), ("B", None)])
def test_p2_invalid_coordinator_requests_do_not_mutate(coordinator, side, lobby):
    engine, wall, mono, path = coordinator
    current = open_coordinator(engine)
    lobby = current if lobby == "current" else lobby
    before = engine.snapshot()["start"]
    for operation in (engine.submit_ready, engine.start_status):
        with pytest.raises(ActionRefused):
            operation(side, lobby)
    assert engine.snapshot()["start"] == before
    assert start_records(path) == []


@pytest.mark.parametrize("phase", ["idle", "contract", "countdown", "running", "over", "error"])
def test_p2_readiness_refused_outside_current_lobby(coordinator, phase):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine._match.enter_phase(phase)
    for operation in (engine.submit_ready, engine.start_status):
        with pytest.raises(ActionRefused):
            operation("A", lobby)
    assert engine.snapshot()["start"]["explicit_ready"] == {"A": False, "B": False}
    assert start_records(path) == []


def test_p2_configured_wait_durations_are_projected(runtime):
    runtime.update(GO_OVERRIDES)
    engine = Engine("mock", runtime=runtime)
    lobby = open_coordinator(engine)
    for status in (engine.snapshot()["start"], engine.start_status("B", lobby)):
        assert status["remaining_s"] <= 12
        assert status["go_poll_s"] == 0.25
        assert status["go_request_timeout_s"] == 2
    assert engine._client is None and engine._thread is None


def test_p2_partial_arrival_keeps_same_go_and_original_arrival_budget(coordinator):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    mono.now += 15
    go = engine.submit_ready("B", lobby)["go"]
    engine.start_status("A", lobby)
    original_readiness_deadline = engine._readiness_deadline
    arrival_deadline = engine.snapshot()["start"]["deadline"]
    mono.now += 20
    engine._match.observe(A="arrived-A")
    before = path.read_bytes()
    guest = engine.start_status("B", lobby)
    public = engine.snapshot()["start"]
    assert guest["phase"] == public["phase"] == "arrival"
    assert guest["go"] == public["go"] == go
    assert guest["launch_authorized"] is True
    assert guest["deadline"] == public["deadline"] == arrival_deadline
    assert guest["remaining_s"] == public["remaining_s"] == engine.go_timing["go_timeout_s"] - 20
    assert public["connected"] == {"A": True, "B": False}
    assert public["start_eligible"] is False
    assert engine._readiness_deadline == original_readiness_deadline
    assert path.read_bytes() == before
    assert all(secret not in path.read_text() for secret in (
        "secret-A", "secret-B", "secret-token-A", "secret-token-B"
    ))


def test_p2_approved_implicit_readiness_requires_current_presence(coordinator):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine._match.observe(A="manual-A")
    engine.continue_start(lobby)
    engine._match.observe(A=None)
    engine.submit_ready("B", lobby)
    assert engine.snapshot()["start"]["implicit_ready"]["A"] is False
    assert engine.snapshot()["start"]["go"] is None
    engine._match.observe(A="approved-A")
    go = engine.submit_ready("B", lobby)["go"]
    assert go
    public = engine.snapshot()["start"]
    assert public["explicit_ready"] == {"A": False, "B": True}
    assert public["implicit_ready"] == {"A": True, "B": False}


def test_p2_open_lobby_updates_do_not_restart_readiness_budget(coordinator):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    deadline = engine.snapshot()["start"]["deadline"]
    engine.submit_ready("A", lobby)
    mono.now += 10
    engine._match.observe()
    public = engine.snapshot()["start"]
    assert public["lobby_id"] == lobby and public["deadline"] == deadline
    assert public["remaining_s"] == engine.go_timing["go_timeout_s"] - 10
    assert public["explicit_ready"] == {"A": True, "B": False}
    assert len(start_records(path)) == 1


def test_p2_completed_arrival_does_not_reauthorize_after_disconnect(coordinator):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    go = engine.submit_ready("B", lobby)["go"]
    engine.start_status("A", lobby)
    engine._match.observe(A="arrived-A", B="arrived-B")
    assert engine.snapshot()["start"]["start_eligible"] is True
    before = path.read_bytes()
    for missing in (None, "A"):
        if missing:
            engine._match.observe(A=None)
        public = engine.snapshot()["start"]
        assert public["phase"] == "complete" and public["go"] == go
        assert public["deadline"] is None and public["remaining_s"] is None
        assert public["start_eligible"] is (missing is None)
        for side in ("A", "B"):
            status = engine.start_status(side, lobby)
            assert status["phase"] == "complete"
            assert status["go"] is None and status["launch_authorized"] is False
    assert path.read_bytes() == before


# P3: all timing comes from the injected service monotonic clock, without sleeps.
@pytest.mark.parametrize("wall_offset", [-3600, 3600])
def test_p3_service_remaining_time_and_readiness_boundary(coordinator, wall_offset):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    opened = mono.now
    deadline = engine.snapshot()["start"]["deadline"]
    wall.now += wall_offset
    for elapsed, remaining in ((30, 90), (31, 89), (119, 1), (120, 0), (240, 0)):
        mono.now = opened + elapsed
        guest = engine.start_status("B", lobby)
        public = engine.snapshot()["start"]
        for key in ("phase", "remaining_s", "deadline", "timeout_latched",
                    "timeout_missing", "pending_decision"):
            assert guest[key] == public[key]
        assert guest["remaining_s"] == remaining
        assert guest["deadline"] == deadline
        assert guest["timeout_latched"] is False
        assert guest["deadline_expired"] is (elapsed >= 120)
        assert guest["launch_authorized"] is False and guest["go"] is None
    assert public["timeout_missing"] == ["B"]
    assert public["pending_decision"] is None
    assert public["degraded_causes"] == []
    assert deadline == 1120
    assert engine._client is None and engine._thread is None
    assert [r["data"]["start"] for r in start_records(path)] == ["ready", "timeout"]


@pytest.mark.parametrize("start_timing", [{}, GO_OVERRIDES], indirect=True)
@pytest.mark.parametrize("late_readiness", [False, True])
def test_p3_late_readiness_latches_before_mutation_and_continues_once(
        coordinator, start_timing, late_readiness):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    budget = engine.go_timing["go_timeout_s"]
    engine.submit_ready("A", lobby)
    mono.now += budget
    # The first late mutation journals the admitted-state timeout before readiness/go.
    status = (engine.submit_ready("B", lobby) if late_readiness
              else engine.start_status("B", lobby))
    assert status["timeout_latched"] is False
    assert status["explicit_ready"] is late_readiness
    assert status["launch_authorized"] is late_readiness
    assert status["deadline_expired"] is (not late_readiness)
    assert status["timeout_missing"] == ([] if late_readiness else ["B"])
    before = path.read_bytes()
    for _ in range(12):
        if late_readiness:
            assert engine.submit_ready("B", lobby)["go"] == status["go"]
        assert engine.start_status("A", lobby)["launch_authorized"] is late_readiness
        assert engine.snapshot()["start"]["timeout_latched"] is False
    assert path.read_bytes() == before
    records = start_records(path)
    assert [r["data"]["start"] for r in records] == (
        ["ready", "timeout", "ready", "go"] if late_readiness else ["ready", "timeout"])
    assert records[1]["data"]["phase"] == "readiness"
    assert records[1]["data"]["missing"] == ["B"]
    mono.now += 7
    if late_readiness:
        with pytest.raises(ActionRefused):
            engine.continue_start(lobby)
        continued = engine.snapshot()["start"]
        assert continued["remaining_s"] == budget - 7
        assert not continued["degraded"] and continued["degraded_causes"] == []
    else:
        continued = engine.continue_start(lobby)
        cause = {"cause": "timeout_continuation", "phase": "readiness", "missing": ["B"]}
        assert continued["degraded_causes"] == [cause]
        assert continued["remaining_s"] == budget
        records = start_records(path)
        assert [r["data"]["start"] for r in records][-2:] == ["continue", "go"]
        assert records[-2]["data"]["cause"] == "timeout_continuation"
        assert records[-2]["data"]["phase"] == "readiness"
        assert records[-2]["data"]["missing"] == ["B"]
    assert continued["phase"] == "arrival" and continued["go"]
    assert continued["timeout_latched"] is False
    assert continued["timeout_missing"] == [] and continued["pending_decision"] is None
    assert continued["explicit_ready"] == {"A": True, "B": late_readiness}
    assert not continued["start_eligible"]
    assert engine.start_status("B", lobby)["go"] == continued["go"]
    assert engine.start_status("B", lobby)["launch_authorized"] is True
    engine.start_status("A", lobby)
    engine._match.observe(A="arrived-A", B="arrived-B")
    public = engine.snapshot()["start"]
    assert public["start_eligible"] is True
    assert public["explicit_ready"] == continued["explicit_ready"]
    assert public["degraded_causes"] == continued["degraded_causes"]
    assert sum(r["data"]["start"] == "go" for r in start_records(path)) == 1
    assert engine._client is None and engine._thread is None


@pytest.mark.parametrize("start_timing", [{}, GO_OVERRIDES], indirect=True)
def test_p3_arrival_continuations_renew_from_decision_and_keep_go(coordinator, start_timing):
    # Historical selector name: arrival continuation is refused and its window stays fixed.
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    budget = engine.go_timing["go_timeout_s"]
    engine.submit_ready("A", lobby)
    go = engine.submit_ready("B", lobby)["go"]
    engine.start_status("A", lobby)
    readiness_deadline = engine._readiness_deadline
    arrival_deadline = engine._arrival_deadline
    deadline = engine.snapshot()["start"]["deadline"]
    engine._match.observe(A="arrived-A")
    mono.now += budget - 1
    assert engine.start_status("B", lobby)["remaining_s"] == 1
    for elapsed in (1, 17, budget):
        mono.now += elapsed
        # A refused continuation must still discover an independently due timeout.
        with pytest.raises(ActionRefused):
            engine.continue_start(lobby)
        status = engine.start_status("B", lobby)
        public = engine.snapshot()["start"]
        assert status["phase"] == "arrival"
        assert status["deadline_expired"] and not status["timeout_latched"]
        assert status["remaining_s"] == 0 and status["deadline"] == deadline
        assert status["timeout_missing"] == ["B"]
        assert status["pending_decision"] is None
        assert status["go"] == go and status["launch_authorized"]
        assert public["go"] == go and not public["start_eligible"]
        assert public["explicit_ready"] == {"A": True, "B": True}
        assert public["connected"] == {"A": True, "B": False}
        assert not public["degraded"] and public["degraded_causes"] == []
        assert engine._arrival_deadline == arrival_deadline
        assert engine._readiness_deadline == readiness_deadline
        before = path.read_bytes()
        for _ in range(5):
            assert not engine.start_status("A", lobby)["launch_authorized"]
            assert engine.submit_ready("B", lobby)["launch_authorized"]
            with pytest.raises(ActionRefused):
                engine.continue_start(lobby)
        assert path.read_bytes() == before
    records = start_records(path)
    assert [r["data"]["start"] for r in records] == ["ready", "ready", "go", "timeout"]
    assert records[-1]["data"]["phase"] == "arrival"
    assert records[-1]["data"]["missing"] == ["B"]
    assert all(secret not in path.read_text() for secret in (
        "secret-A", "secret-B", "secret-token-A", "secret-token-B"
    ))
    if start_timing:
        assert engine.start_status("B", lobby)["go_poll_s"] == 0.25
        assert engine.start_status("B", lobby)["go_request_timeout_s"] == 2
        assert engine.runtime["upnp"]["request_timeout_s"] == 3
    assert engine._client is None and engine._thread is None


@pytest.mark.parametrize("start_timing", [{}, GO_OVERRIDES], indirect=True)
@pytest.mark.parametrize("both_ready", [False, True])
def test_p3_readiness_continuation_renews_while_another_decision_blocks_go(
        coordinator, start_timing, both_ready):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    pending = {"cause": "legacy_bypass", "side": "A"}
    engine._match.observe(A="manual-A")
    if both_ready:
        engine.submit_ready("A", lobby)
        engine.submit_ready("B", lobby)
    budget = engine.go_timing["go_timeout_s"]
    deadline = engine._readiness_deadline
    mono.now += budget
    expired = engine.snapshot()["start"]
    assert expired["deadline_expired"] and not expired["timeout_latched"]
    assert expired["pending_decision"] == pending
    assert expired["timeout_missing"] == ([] if both_ready else ["A", "B"])
    mono.now += 7
    continued = engine.continue_start(lobby)
    assert continued["pending_decision"] is None and continued["degraded"]
    assert continued["implicit_ready"] == {"A": True, "B": False}
    assert continued["explicit_ready"] == {"A": both_ready, "B": both_ready}
    assert continued["degraded_causes"] == [pending]
    if both_ready:
        assert continued["go"] and continued["remaining_s"] == budget
        assert not continued["deadline_expired"] and continued["timeout_missing"] == []
        with pytest.raises(ActionRefused):
            engine.continue_start(lobby)
    else:
        assert continued["phase"] == "readiness" and continued["go"] is None
        assert continued["deadline_expired"] and continued["remaining_s"] == 0
        assert continued["timeout_missing"] == ["A", "B"]
        assert engine._readiness_deadline == deadline
        before = path.read_bytes()
        for elapsed in (0, budget - 1, budget):
            mono.now = deadline + 7 + elapsed
            engine._match.observe()
            status = engine.start_status("B", lobby)
            assert status["remaining_s"] == 0 and status["deadline_expired"]
            assert not status["launch_authorized"] and status["pending_decision"] is None
            assert engine._readiness_deadline == deadline
        assert path.read_bytes() == before
        forced = engine.continue_start(lobby)
        assert forced["go"] and forced["remaining_s"] == budget
        assert forced["explicit_ready"] == {"A": False, "B": False}
        assert forced["degraded_causes"] == [pending, {
            "cause": "timeout_continuation", "phase": "readiness", "missing": ["B"]}]
    records = start_records(path)
    assert [r["data"]["start"] for r in records] == (
        ["bypass"] + (["ready", "ready"] if both_ready else [])
        + ["timeout", "continue"] + ([] if both_ready else ["continue"]) + ["go"]
    )
    approvals = [r for r in records if r["data"]["start"] == "continue"]
    assert approvals[0]["side"] == "A"
    assert approvals[0]["data"]["cause"] == "bypass_continuation"
    assert engine._client is None and engine._thread is None


@pytest.mark.parametrize("operation", ["ready", "continue", "status"])
def test_p3_callers_wait_for_their_records_when_snapshot_is_writing(
        coordinator, monkeypatch, operation):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    if operation == "status":
        # A readiness producer can be preempted between enqueueing and flushing;
        # snapshot then takes over its ready record before status discovers expiry.
        engine._change_state(lambda current: setattr(
            current.start, "explicit_ready", {"A": True, "B": False}
        ))
        with engine.lock:
            engine._queue_start_record("ready", "A")
    else:
        mono.now += engine.go_timing["go_timeout_s"]
    syncing, release, waiting = Event(), Event(), Event()
    fsync = journal.os.fsync
    condition_wait = engine._start_written.wait

    def blocked_fsync(descriptor):
        syncing.set()
        assert release.wait(timeout=5)
        fsync(descriptor)

    def observed_wait(timeout=None):
        waiting.set()
        return condition_wait(timeout)

    monkeypatch.setattr(journal.os, "fsync", blocked_fsync)
    monkeypatch.setattr(engine._start_written, "wait", observed_wait)
    with ThreadPoolExecutor(max_workers=3) as pool:
        writer = pool.submit(engine.snapshot)
        try:
            assert syncing.wait(timeout=5)
            if operation == "status":
                mono.now += engine.go_timing["go_timeout_s"]
            if operation == "ready":
                reply = pool.submit(engine.submit_ready, "B", lobby)
            elif operation == "continue":
                reply = pool.submit(engine.continue_start, lobby)
            else:
                reply = pool.submit(engine.start_status, "B", lobby)
            assert waiting.wait(timeout=1)
            assert not reply.done()
            # Waiting for the writer releases the engine lock; state remains readable.
            pool.submit(engine.snapshot).result(timeout=1)
            waiting.clear()
            other_reply = pool.submit(engine.start_status, "A", lobby)
            assert waiting.wait(timeout=1)
            assert not other_reply.done()
        finally:
            release.set()
        writer.result(timeout=5)
        result = reply.result(timeout=5)
        other_status = other_reply.result(timeout=5)
    expected = {
        "ready": ["timeout", "ready"],
        "continue": ["timeout", "continue", "go"],
        "status": ["ready", "timeout"],
    }
    assert [r["data"]["start"] for r in start_records(path)] == expected[operation]
    assert result["timeout_latched"] is False
    assert result["deadline_expired"] is (operation != "continue")
    assert result["timeout_missing"] == ([] if operation == "continue" else (
        ["B"] if operation == "status" else ["A", "B"]))
    assert other_status["deadline_expired"] is (operation != "continue")
    assert other_status["go"] == result["go"]
    assert all(r["data"]["lobby_id"] == lobby for r in start_records(path))


@pytest.mark.parametrize("expired_phase", ["readiness", "arrival"])
def test_p3_two_late_presence_facts_do_not_clear_timeout(coordinator, expired_phase):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    if expired_phase == "arrival":
        engine.submit_ready("A", lobby)
        go = engine.submit_ready("B", lobby)["go"]
    mono.now += engine.go_timing["go_timeout_s"]
    # Expiration uses the admitted state before both late presence facts.
    engine._match.observe(A="late-A", B="late-B")
    public = engine.snapshot()["start"]
    assert public["connected"] == {"A": True, "B": True}
    assert public["timeout_latched"] is False
    timeouts = [r["data"] for r in start_records(path) if r["data"]["start"] == "timeout"]
    assert len(timeouts) == 1 and timeouts[0]["missing"] == ["A", "B"]
    assert timeouts[0]["phase"] == expired_phase
    if expired_phase == "readiness":
        assert public["phase"] == "readiness" and public["deadline_expired"]
        assert public["timeout_missing"] == ["A", "B"] and public["remaining_s"] == 0
        assert not public["start_eligible"]
        assert not engine.start_status("B", lobby)["launch_authorized"]
        assert public["pending_decision"] == {"cause": "legacy_bypass", "side": "A"}
        assert engine.continue_start(lobby)["go"] is None
        assert engine.continue_start(lobby)["start_eligible"] is True
        assert [r["side"] for r in start_records(path)
                if r["data"]["start"] == "continue"] == ["A", "B"]
    else:
        assert public["phase"] == "complete" and public["go"] == go
        assert public["start_eligible"]
        assert public["deadline"] is public["remaining_s"] is None
        assert not public["deadline_expired"] and public["timeout_missing"] == []
        assert public["degraded_causes"] == [{"cause": "legacy_bypass", "side": "A"}]
        assert public["degraded"] and public["pending_decision"] is None
        with pytest.raises(ActionRefused):
            engine.continue_start(lobby)
    assert sum(r["data"]["start"] == "go" for r in start_records(path)) == 1


@pytest.mark.parametrize("first_read", ["snapshot", "status", "ready", "continue"])
def test_p3_each_entry_reconciles_expiration(coordinator, first_read):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    mono.now += engine.go_timing["go_timeout_s"]
    if first_read == "snapshot":
        engine.snapshot()
    elif first_read == "status":
        engine.start_status("A", lobby)
    elif first_read == "ready":
        engine.submit_ready("A", lobby)
    else:
        engine.continue_start(lobby)
    timeouts = [r for r in start_records(path) if r["data"]["start"] == "timeout"]
    assert len(timeouts) == 1 and timeouts[0]["data"]["missing"] == ["A", "B"]


def test_p3_concurrent_expiration_reads_and_continuations_are_idempotent(coordinator):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    mono.now += engine.go_timing["go_timeout_s"]
    count = 12
    barrier = Barrier(count)

    def read(index):
        barrier.wait(timeout=5)
        return engine.snapshot()["start"] if index % 2 else engine.start_status("A", lobby)

    with ThreadPoolExecutor(max_workers=count) as pool:
        statuses = list(pool.map(read, range(count)))
    assert all(s["deadline_expired"] and not s["timeout_latched"] for s in statuses)
    assert all(s["timeout_missing"] == ["A", "B"] for s in statuses)
    assert len(start_records(path)) == 1
    barrier = Barrier(count)

    def proceed(_):
        barrier.wait(timeout=5)
        try:
            return engine.continue_start(lobby)
        except ActionRefused:
            return None

    with ThreadPoolExecutor(max_workers=count) as pool:
        results = list(pool.map(proceed, range(count)))
    assert sum(s is not None for s in results) == 1
    forced = next(s for s in results if s is not None)
    cause = {"cause": "timeout_continuation", "phase": "readiness", "missing": ["A", "B"]}
    assert forced["degraded_causes"] == [cause] and forced["degraded"]
    assert forced["explicit_ready"] == {"A": False, "B": False}
    facts = start_records(path)
    assert [r["data"]["start"] for r in facts] == ["timeout", "continue", "go"]
    assert facts[0]["data"] == {
        "start": "timeout", "lobby_id": lobby, "phase": "readiness", "missing": ["A", "B"]}
    assert facts[1]["data"] == {"start": "continue", "lobby_id": lobby, **cause}
    assert all(r["data"]["lobby_id"] == lobby for r in facts)


@pytest.mark.parametrize("state", ["idle", "pending", "wrong_lobby", "after_go", "cancelled"])
def test_p3_continuation_refused_without_applicable_current_decision(coordinator, state):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine) if state != "idle" else "no-lobby"
    if state == "after_go":
        engine.submit_ready("A", lobby)
        engine.submit_ready("B", lobby)
    if state in ("wrong_lobby", "cancelled"):
        mono.now += engine.go_timing["go_timeout_s"]
        engine.snapshot()
    if state == "cancelled":
        # Same cancellation authority checked by all coordinator operations.
        engine._stop.set()
        for operation in (engine.submit_ready, engine.start_status):
            with pytest.raises(ActionRefused):
                operation("A", lobby)
    before = path.read_bytes()
    public = engine.snapshot()["start"]
    with pytest.raises(ActionRefused):
        engine.continue_start("wrong" if state == "wrong_lobby" else lobby)
    assert engine.snapshot()["start"] == public
    assert path.read_bytes() == before


def test_p3_expiration_during_go_journal_write_suspends_returned_authorization(
        coordinator, monkeypatch):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    syncing, release, waiting = Event(), Event(), Event()
    fsync = journal.os.fsync
    condition_wait = engine._start_written.wait

    def blocked_fsync(descriptor):
        syncing.set()
        assert release.wait(timeout=5)
        fsync(descriptor)

    def observed_wait(timeout=None):
        waiting.set()
        return condition_wait(timeout)

    monkeypatch.setattr(journal.os, "fsync", blocked_fsync)
    monkeypatch.setattr(engine._start_written, "wait", observed_wait)
    with ThreadPoolExecutor(max_workers=3) as pool:
        submitted = pool.submit(engine.submit_ready, "B", lobby)
        try:
            assert syncing.wait(timeout=5)
            mono.now += engine.go_timing["go_timeout_s"]
            public = pool.submit(engine.snapshot).result(timeout=1)["start"]
            pending_status = pool.submit(engine.start_status, "A", lobby)
            assert waiting.wait(timeout=1)
            assert not pending_status.done()
            assert public["timeout_latched"] is False
            assert public["deadline_expired"] is True and public["go"]
            assert pool.submit(engine.snapshot).result(timeout=1)["start"] == public
        finally:
            release.set()
        result = submitted.result(timeout=5)
        status = pending_status.result(timeout=5)
    assert public["timeout_latched"] is status["timeout_latched"] is False
    assert public["deadline_expired"] is status["deadline_expired"] is True
    assert public["go"] == status["go"] and status["go"]
    assert status["launch_authorized"] is True
    assert result["timeout_latched"] is False
    assert result["deadline_expired"] is True
    assert result["launch_authorized"] is True and result["go"] == status["go"]
    records = start_records(path)
    assert [r["data"]["start"] for r in records] == [
        "ready", "ready", "go", "timeout"
    ]
    assert all(r["data"]["lobby_id"] == lobby for r in records)
    assert [r["side"] for r in records[:2]] == ["A", "B"]


def test_p3_arrivals_before_deadline_complete_without_timeout(coordinator):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    delivered = engine.submit_ready("B", lobby)
    go = delivered["go"]
    engine.start_status("A", lobby)
    mono.now += engine.go_timing["go_timeout_s"] - 1
    engine._match.observe(A="on-time-A", B="on-time-B")
    mono.now += 1000
    public = engine.snapshot()["start"]
    assert public["phase"] == "complete" and public["start_eligible"] is True
    assert public["timeout_latched"] is False and public["pending_decision"] is None
    assert public["deadline"] is None and public["remaining_s"] is None
    assert public["go"] == go
    assert [r["data"]["start"] for r in start_records(path)] == ["ready", "ready", "go"]


@pytest.mark.parametrize("expired_phase", ["readiness", "arrival"])
@pytest.mark.parametrize("expired", [False, True])
def test_p3_timeout_cancellation_stays_available(coordinator, monkeypatch, expired_phase, expired):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    delivered = engine.submit_ready("B", lobby) if expired_phase == "arrival" else None
    mono.now += engine.go_timing["go_timeout_s"] - (0 if expired else 1)
    waiting = engine.snapshot()["start"]
    assert waiting["deadline_expired"] is expired
    assert waiting["timeout_latched"] is False
    # No servers exist in this fixture; cancellation still uses the actual local action.
    monkeypatch.setattr(engine._match, "shutdown", lambda: True)
    assert engine.action("cancel")[0] is True
    for operation in (engine.submit_ready, engine.start_status):
        with pytest.raises(ActionRefused):
            operation("A", lobby)
    with pytest.raises(ActionRefused):
        engine.continue_start(lobby)
    # A previously returned go is a fact already delivered, never a mutable revocation.
    if delivered is not None:
        assert delivered["launch_authorized"] is True and delivered["go"]
    for _ in range(3):
        engine.action("cancel")
        engine._cancel_state()
    assert_discarded_start(engine)
    records = read_journal(path).records
    assert sum(r["data"].get("start_invalidated", False) for r in records) == 1
    assert [r["data"]["start"] for r in start_records(path)] == (
        ["ready"] + (["ready", "go"] if delivered is not None else [])
        + (["timeout"] if expired else []))
    assert engine._client is None and engine._thread is None


# P4: observations are accepted facts, never launch permission.
@pytest.mark.parametrize("ready_sides", [("B",), ("A", "B")])
def test_p4_bypass_blocks_even_explicit_readiness_until_approval(coordinator, ready_sides):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine._match.observe(A="manual-A")
    for side in ready_sides:
        engine.submit_ready(side, lobby)
    public = engine.snapshot()["start"]
    cause = {"cause": "legacy_bypass", "side": "A"}
    assert public["go"] is None and public["start_eligible"] is False
    assert public["pending_decision"] == cause
    assert public["degraded"] is True and public["degraded_causes"] == [cause]
    assert public["connected"] == {"A": True, "B": False}
    assert engine.state.players["A"] == "manual-A"
    assert not any(r["data"]["start"] == "go" for r in start_records(path))
    continued = engine.continue_start(lobby)
    assert continued["go"] and continued["pending_decision"] is None
    assert continued["explicit_ready"] == {"A": "A" in ready_sides, "B": True}
    assert continued["implicit_ready"] == {"A": True, "B": False}
    assert continued["start_eligible"] is False
    assert engine.start_status("B", lobby)["go"] == continued["go"]
    engine._match.observe(B="supported-B")
    assert engine.snapshot()["start"]["start_eligible"] is True
    assert engine.snapshot()["start"]["degraded_causes"] == [cause]
    records = start_records(path)
    assert sum(r["data"]["start"] == "go" for r in records) == 1
    bypass = [r for r in records if r["data"]["start"] == "bypass"]
    approvals = [r for r in records if r["data"].get("cause") == "bypass_continuation"]
    assert len(bypass) == len(approvals) == 1
    assert bypass[0]["side"] == approvals[0]["side"] == "A"
    assert bypass[0]["data"]["cause"] == "legacy_bypass"


@pytest.mark.parametrize("disconnect", [False, True])
def test_p4_early_approval_preserves_deadline_and_requires_current_presence(coordinator, disconnect):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    deadline = engine._readiness_deadline
    mono.now += 30
    engine._match.observe(A="manual-A")
    continued = engine.continue_start(lobby)
    assert continued["go"] is None and continued["implicit_ready"]["A"] is True
    assert continued["explicit_ready"]["A"] is False
    assert engine._readiness_deadline == deadline
    assert continued["remaining_s"] == 90
    if disconnect:
        engine._match.observe(A=None)
    engine.submit_ready("B", lobby)
    public = engine.snapshot()["start"]
    assert public["implicit_ready"]["A"] is (not disconnect)
    assert bool(public["go"]) is (not disconnect)
    if disconnect:
        engine._match.observe(A="returned-A")
    go = engine.start_status("B", lobby)["go"]
    assert go
    assert engine.snapshot()["start"]["start_eligible"] is False
    assert sum(r["data"]["start"] == "bypass" for r in start_records(path)) == 1


@pytest.mark.parametrize("timeout_first", [False, True])
def test_p4_timeout_and_bypass_each_require_a_decision(coordinator, timeout_first):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    if timeout_first:
        mono.now += 120
        assert engine.snapshot()["start"]["deadline_expired"]
    engine._match.observe(A="manual-A")
    if not timeout_first:
        mono.now += 120
    engine.submit_ready("A", lobby)
    engine.submit_ready("B", lobby)
    pending = {"cause": "legacy_bypass", "side": "A"}
    assert engine.snapshot()["start"]["pending_decision"] == pending
    for side in ("A", "B"):
        status = engine.start_status(side, lobby)
        assert status["deadline_expired"] and not status["timeout_latched"]
        assert status["pending_decision"] == pending
        assert not status["launch_authorized"]
    approved = engine.continue_start(lobby)
    assert approved["go"] and approved["pending_decision"] is None
    assert not approved["start_eligible"]
    assert approved["degraded_causes"] == [pending]
    assert approved["explicit_ready"] == {"A": True, "B": True}
    assert approved["remaining_s"] == 120 and not approved["deadline_expired"]
    before = path.read_bytes()
    with pytest.raises(ActionRefused):
        engine.continue_start(lobby)
    assert path.read_bytes() == before
    records = start_records(path)
    assert [r["data"]["start"] for r in records] == (
        ["timeout", "bypass"] if timeout_first else ["bypass", "timeout"]
    ) + ["ready", "ready", "continue", "go"]
    assert [r["data"]["cause"] for r in records if r["data"]["start"] == "continue"] == [
        "bypass_continuation"]


@pytest.mark.parametrize("coordinator", [("mock", "host"), ("mock", "referee")], indirect=True)
def test_p4_refused_simulated_join_releases_its_slot(coordinator, monkeypatch):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    submit_ready = engine.submit_ready

    def cancelled_ready(side, lobby_id):
        engine._stop.set()
        return submit_ready(side, lobby_id)

    with monkeypatch.context() as patch:
        patch.setattr(engine, "submit_ready", cancelled_ready)
        assert engine.action("simulate_join") == (False, "lobby de démarrage indisponible")
    assert engine._mock_start_actions == {}
    assert engine._mock_participants == set()
    assert engine.snapshot()["start"]["explicit_ready"] == {"A": False, "B": False}
    engine._stop.clear()
    assert engine.action("simulate_join")[0] is True
    side = "A" if engine._referee() else "B"
    assert engine._mock_participants == {side}
    assert engine.start_status(side, lobby)["explicit_ready"] is True


@pytest.mark.parametrize("coordinator", [("mock", "host"), ("mock", "referee")], indirect=True)
def test_p4_refused_old_simulated_join_preserves_new_lobby_slot(coordinator, monkeypatch):
    engine, wall, mono, path = coordinator
    old_lobby = open_coordinator(engine)
    submit_ready = engine.submit_ready

    def replaced_lobby_ready(side, lobby_id):
        with engine.lock:
            engine._open_start()
        monkeypatch.setattr(engine, "submit_ready", submit_ready)
        assert engine.action("simulate_join")[0] is True
        return submit_ready(side, lobby_id)

    monkeypatch.setattr(engine, "submit_ready", replaced_lobby_ready)
    assert engine.action("simulate_join") == (False, "lobby de démarrage indisponible")
    assert engine._mock_start_actions == {}
    assert engine.snapshot()["start"]["lobby_id"] != old_lobby
    side = "A" if engine._referee() else "B"
    assert engine._mock_participants == {side}
    assert engine.snapshot()["start"]["explicit_ready"][side] is True


def test_p4_bypass_approval_does_not_extend_readiness_expiration(coordinator):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine._match.observe(A="manual-A")
    deadline = engine._readiness_deadline
    mono.now += 119
    approved = engine.continue_start(lobby)
    assert approved["remaining_s"] == 1 and approved["go"] is None
    assert engine._readiness_deadline == deadline
    mono.now += 1
    status = engine.submit_ready("B", lobby)
    assert not status["timeout_latched"] and status["go"]
    assert not status["deadline_expired"] and status["remaining_s"] == 120
    assert status["degraded_causes"] == [{"cause": "legacy_bypass", "side": "A"}]
    assert engine.snapshot()["start"]["explicit_ready"] == {"A": False, "B": True}
    with pytest.raises(ActionRefused):
        engine.continue_start(lobby)
    records = start_records(path)
    assert [r["data"]["start"] for r in records] == [
        "bypass", "continue", "timeout", "ready", "go"]
    assert records[2]["data"]["missing"] == ["B"]


def test_p4_both_bypasses_and_repeated_telemetry_are_idempotent(coordinator):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine._match.observe(A="manual-A", B="manual-B")
    before = path.read_bytes()
    for _ in range(5):
        engine._match.observe(A="manual-A", B="manual-B")
        engine.snapshot()
        engine.start_status("B", lobby)
    assert path.read_bytes() == before
    assert len(engine.snapshot()["start"]["degraded_causes"]) == 2
    assert engine.continue_start(lobby)["go"] is None
    approved = engine.continue_start(lobby)
    assert approved["go"] and approved["start_eligible"] is True
    assert approved["explicit_ready"] == {"A": False, "B": False}
    assert sum(r["data"]["start"] == "bypass" for r in start_records(path)) == 2


@pytest.mark.parametrize("ready", [False, True])
def test_p4_post_go_bypass_keeps_go_and_arrival_interval(coordinator, ready):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    if ready:
        engine.submit_ready("A", lobby)
        go = engine.submit_ready("B", lobby)["go"]
    else:
        mono.now += 120
        go = engine.continue_start(lobby)["go"]
    # A has never retrieved go; B's supported status operation has done so.
    engine.start_status("B", lobby)
    arrival_deadline = engine._arrival_deadline
    mono.now += 10
    engine._match.observe(A="manual-A")
    public = engine.snapshot()["start"]
    assert public["go"] == go and public["pending_decision"] is None
    assert public["degraded_causes"][-1] == {"cause": "legacy_bypass", "side": "A"}
    assert public["remaining_s"] == 110
    assert engine._arrival_deadline == arrival_deadline
    before = path.read_bytes()
    engine._match.observe(A="manual-A")
    assert engine.start_status("B", lobby)["go"] == go
    assert path.read_bytes() == before
    assert sum(r["data"]["start"] == "go" for r in start_records(path)) == 1
    assert engine._client is None and engine._thread is None


# P5: lifecycle identity and invitation consistency; no live listeners or match pump.
def restart_coordinator(engine, monkeypatch, *, rematch=False):
    payload = dict(engine.state.config)
    # Exercise the actual begin/rematch reset without preparing servers or dispatching work.
    with monkeypatch.context() as patch:
        patch.setattr("threading.Thread.start", lambda self: None)
        assert engine.action("rematch" if rematch else "start", payload)[0]
    engine._thread = None
    with engine.lock:
        # Invitation authority is generated normally, with network/listeners excluded.
        with monkeypatch.context() as patch:
            patch.setattr("service.engine.local_ip", lambda: "127.0.0.1")
            patch.setattr(engine, "_open_share", lambda: None)
            engine._open_invite(None)
    return open_coordinator(engine)


def assert_discarded_start(engine):
    expected = {**initial_start(), "phase": "terminated",
                "go_poll_s": engine.go_timing["go_poll_s"],
                "go_request_timeout_s": engine.go_timing["go_request_timeout_s"]}
    assert engine.snapshot()["start"] == expected
    assert engine._readiness_deadline is engine._arrival_deadline is None
    assert engine._start_mono_origin == engine._start_wall_origin == 0
    assert not engine._go_delivered
    assert not engine._mock_participants and not engine._mock_launched
    assert engine._local_prepared is engine._local_preparing is None
    assert engine._local_launch_go is engine._local_dispatching is engine._local_waiter is None


@pytest.mark.parametrize("coordinator", [("real", "host"), ("real", "referee")], indirect=True)
@pytest.mark.parametrize("merge", ["result", "failure"])
def test_p5_cancel_keeps_invite_tokens_until_share_cleanup(coordinator, monkeypatch, merge):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine._detected_ip = "192.168.1.2"
    sides = ("B", "A") if engine._referee() else ("B",)
    closed = []
    engine._share = SimpleNamespace(available=True, close=lambda: closed.append("B"))
    if engine._referee():
        engine._share_a = SimpleNamespace(available=True, close=lambda: closed.append("A"))
    monkeypatch.setattr(engine, "_read_mod", lambda: ())
    assert engine.set_invite_address("duel.example")[0]
    monkeypatch.setattr(engine._match, "shutdown", lambda: True)

    assert engine.action("cancel")[0]
    assert engine.state.phase == "lobby"  # The match thread has not cleaned up yet.
    assert_discarded_start(engine)
    with pytest.raises(ActionRefused):
        engine.start_status("B", lobby)

    for side in sides:
        before = engine.state.invite
        with engine.lock:
            cfg = upnp.merged_config(engine.runtime)
            click = wall.now, mono.now
            if merge == "result":
                engine._merge_opening({"status": upnp.NO_GATEWAY}, None, [], cfg, click, side)
            else:
                engine._merge_failed(engine._upnp_ports(side), None, cfg, click, side)
        assert engine.state.invite is not before
        for invited_side in sides:
            invite = engine.state.invite if invited_side == "B" else engine.state.invite["A"]
            assert invite["share_available"] is True
            assert f"/secret-token-{invited_side}/" in invite["link"]
            assert invite["qr_text"] == invite["link"]
        assert closed == []

    engine._cancel_state()
    assert engine._share is engine._share_a is None
    assert engine._share_token is engine._share_token_a is None
    assert sorted(closed) == sorted(sides)


def test_p5_cancel_before_delayed_second_readiness(coordinator, monkeypatch):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    admitted, resume = Event(), Event()

    def delayed_ready():
        with engine.lock:
            engine._require_start_lobby("B", lobby)
        admitted.set()
        assert resume.wait(timeout=5)
        return engine.submit_ready("B", lobby)

    monkeypatch.setattr(engine._match, "shutdown", lambda: True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        delayed = pool.submit(delayed_ready)
        try:
            assert admitted.wait(timeout=5)
            assert engine.action("cancel")[0]
            # Revocation is visible before cleanup or any delayed operation resumes.
            assert_discarded_start(engine)
        finally:
            resume.set()
        with pytest.raises(ActionRefused):
            delayed.result(timeout=5)
    assert not any(r["data"]["start"] == "go" for r in start_records(path))
    for operation in (engine.submit_ready, engine.start_status):
        with pytest.raises(ActionRefused):
            operation("B", lobby)


@pytest.mark.parametrize("termination", ["cancel", "error", "shutdown", "rematch"])
def test_p5_termination_discards_live_state_and_new_lobby_is_fresh(
    coordinator, monkeypatch, termination
):
    engine, wall, mono, path = coordinator
    old = open_coordinator(engine)
    passwords = {key: engine.state.config[key] for key in ("password", "host_password")}
    engine._match.observe(A="legacy-A")
    engine.continue_start(old)
    engine.submit_ready("B", old)
    engine.start_status("A", old)
    engine._mock_participants.add("B")
    engine._mock_launched.add("A")
    engine._local_prepared = (old, None)
    engine._local_preparing = engine._local_waiter = old
    engine._local_dispatching = engine._local_launch_go = engine.state.start.go
    mono.now += engine.go_timing["go_timeout_s"]
    waiting = engine.snapshot()["start"]
    assert waiting["deadline_expired"] and not waiting["timeout_latched"]
    assert waiting["degraded_causes"] == [{"cause": "legacy_bypass", "side": "A"}]
    monkeypatch.setattr(engine._match, "shutdown", lambda: True)
    if termination == "cancel":
        assert engine.action("cancel")[0]
        assert_discarded_start(engine)
        engine._cancel_state()
    elif termination == "error":
        engine._fail("coordinator error")
    elif termination == "shutdown":
        assert engine.shutdown()
    else:
        # A completed match preserves causes through running, then revokes authority.
        engine._match.enter_phase("running")
        assert engine.snapshot()["start"]["degraded_causes"]
        engine._match.enter_phase("over")
    assert_discarded_start(engine)
    assert engine._share_token is engine._share_token_a is None
    for operation in (engine.submit_ready, engine.start_status):
        for side in ("A", "B"):
            with pytest.raises(ActionRefused):
                operation(side, old)
    with pytest.raises(ActionRefused):
        engine.continue_start(old)
    if termination == "shutdown":
        return  # Shutdown permanently closes this service.
    mono.now += 30
    new = restart_coordinator(engine, monkeypatch, rematch=termination == "rematch")
    assert new and new != old
    fresh = engine.snapshot()["start"]
    assert fresh == {**initial_start(), "phase": "readiness", "lobby_id": new,
                     "deadline": wall.now + engine.go_timing["go_timeout_s"],
                     "remaining_s": engine.go_timing["go_timeout_s"],
                     "go_poll_s": engine.go_timing["go_poll_s"],
                     "go_request_timeout_s": engine.go_timing["go_request_timeout_s"]}
    assert engine._arrival_deadline is None and engine._readiness_deadline is not None
    assert not engine._go_delivered and not engine._mock_participants and not engine._mock_launched
    assert engine._local_prepared is engine._local_preparing is None
    assert engine._local_launch_go is engine._local_dispatching is engine._local_waiter is None
    assert engine._share_token and engine._share_token != "secret-token-B"
    if engine._referee():
        assert engine._share_token_a and engine._share_token_a != "secret-token-A"
    if termination == "rematch":
        assert {key: engine.state.config[key] for key in passwords} == passwords
    for operation in (engine.submit_ready, engine.start_status):
        with pytest.raises(ActionRefused):
            operation("B", old)
    with pytest.raises(ActionRefused):
        engine.continue_start(old)
    assert engine.snapshot()["start"] == fresh


@pytest.mark.parametrize("operation", ["ready", "status", "continue"])
@pytest.mark.parametrize("termination", ["cancel", "error", "shutdown", "rematch"])
def test_p5_admitted_operation_cannot_return_or_mutate_replacement_lobby(
    coordinator, monkeypatch, operation, termination
):
    engine, wall, mono, path = coordinator
    old = open_coordinator(engine)
    if operation == "continue":
        engine._match.observe(A="legacy-A")
    else:
        engine.submit_ready("A", old)
    admitted, resume = Event(), Event()
    flush = engine._flush_start_records

    def delayed_flush(*, wait=False):
        if not admitted.is_set():
            admitted.set()
            assert resume.wait(timeout=5)
        return flush(wait=wait)

    monkeypatch.setattr(engine._match, "shutdown", lambda: True)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with monkeypatch.context() as patch:
            patch.setattr(engine, "_flush_start_records", delayed_flush)
            call = (lambda: engine.continue_start(old)) if operation == "continue" else (
                lambda: (engine.submit_ready if operation == "ready" else engine.start_status)("B", old)
            )
            delayed = pool.submit(call)
            try:
                assert admitted.wait(timeout=5)
                if termination == "cancel":
                    assert engine.action("cancel")[0]
                    engine._cancel_state()
                elif termination == "error":
                    engine._fail("delayed operation failure")
                elif termination == "shutdown":
                    assert engine.shutdown()
                else:
                    engine._match.enter_phase("over")
                if termination != "shutdown":
                    new = restart_coordinator(engine, monkeypatch, rematch=termination == "rematch")
                    assert new != old
                fresh = engine.snapshot()["start"]
            finally:
                resume.set()
            with pytest.raises(ActionRefused):
                delayed.result(timeout=5)
        assert engine.snapshot()["start"] == fresh
    assert engine._go_delivered == set()
    if operation == "continue":
        # A refused response after invalidation does not roll back an admitted decision.
        approvals = [r for r in start_records(path) if r["data"]["start"] == "continue"]
        assert len(approvals) == 1
        assert approvals[0]["data"]["lobby_id"] == old
        assert approvals[0]["data"]["cause"] == "bypass_continuation"


def test_p5_legacy_credentials_reconnect_on_rematch_requires_new_approval(coordinator, monkeypatch):
    engine, wall, mono, path = coordinator
    old = open_coordinator(engine)
    passwords = {key: engine.state.config[key] for key in ("password", "host_password")}
    engine._match.observe(A="legacy-A")
    engine.continue_start(old)
    engine.submit_ready("B", old)
    engine._match.enter_phase("running")
    assert engine.snapshot()["start"]["degraded_causes"] == [
        {"cause": "legacy_bypass", "side": "A"}
    ]
    engine._match.enter_phase("over")
    new = restart_coordinator(engine, monkeypatch, rematch=True)
    assert {key: engine.state.config[key] for key in passwords} == passwords
    # Equivalent to a manual/legacy join authenticated with these retained game passwords.
    engine._match.observe(A="legacy-A", B=None)
    engine.submit_ready("B", new)
    pending = engine.snapshot()["start"]
    assert engine.state.players["A"] == "legacy-A"
    assert pending["pending_decision"] == {"cause": "legacy_bypass", "side": "A"}
    assert pending["explicit_ready"] == {"A": False, "B": True}
    assert pending["implicit_ready"] == {"A": False, "B": False}
    assert pending["go"] is None
    with pytest.raises(ActionRefused):
        engine.continue_start(old)
    with pytest.raises(ActionRefused):
        engine.start_status("A", old)
    approved = engine.continue_start(new)
    assert approved["implicit_ready"] == {"A": True, "B": False}
    assert approved["explicit_ready"] == {"A": False, "B": True}
    assert engine.start_status("B", new)["go"] == approved["go"]
    approvals = [r for r in start_records(path) if r["data"].get("cause") == "bypass_continuation"]
    assert [r["data"]["lobby_id"] for r in approvals] == [old, new]


@pytest.mark.parametrize("coordinator", [("mock", "host"), ("mock", "referee")], indirect=True)
def test_p5_delayed_mock_arrival_cannot_apply_to_new_lobby(coordinator, monkeypatch):
    engine, wall, mono, path = coordinator
    old = open_coordinator(engine)
    engine._mock_participants.update(("A", "B"))
    engine.submit_ready("A", old)
    engine.submit_ready("B", old)
    applying, resume = Event(), Event()
    change_state = engine._change_state

    def delayed_apply(change, **scope):
        applying.set()
        assert resume.wait(timeout=5)
        return change_state(change, **scope)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with monkeypatch.context() as patch:
            patch.setattr(engine, "_change_state", delayed_apply)
            arrival = pool.submit(engine._advance_mock_start, old)
            try:
                assert applying.wait(timeout=5)
                engine._cancel_state()
                new = restart_coordinator(engine, monkeypatch)
                assert new != old
                # A stale application must not even reconcile deadlines in the new lobby.
                mono.now += engine.go_timing["go_timeout_s"]
                fresh = engine.state.start.to_dict()
            finally:
                resume.set()
            with pytest.raises(ActionRefused):
                arrival.result(timeout=5)
        assert engine.state.start.to_dict() == fresh
    assert engine.state.players == {"A": None, "B": None}
    assert not engine._mock_launched


# P8: the generated PowerShell consumes real coordinator responses over loopback.
@pytest.mark.parametrize("coordinator", [("real", "host"), ("real", "referee")], indirect=True)
@pytest.mark.parametrize("start_timing", [{}, GO_OVERRIDES], indirect=True)
@pytest.mark.parametrize("check", [False, True])
def test_p8_generated_gate_reopens_real_latch_and_rejects_rematch(
    coordinator, start_timing, check, tmp_path, monkeypatch, observable_binary
):
    from doubles.launcher_check import observable_client
    from service.guest_launcher import build_launcher, launcher_code
    from service.preflight import MOD_SRC
    from test_guest_launcher import (
        ADDRESS, INVITATION, PASSWORD, StartService, elapsed_events, launches, run_embedded_check,
    )

    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine._share_token = token = "b" * 32
    args = observable_client(tmp_path, observable_binary)
    budget = engine.go_timing["go_timeout_s"]
    origin = mono.now
    mono.now += 30 if not start_timing else 3
    with StartService(lobby_id=lobby, token=token) as service:
        replies = []

        def current():
            method = service.calls[-1][0]
            assert [(key.lower(), value) for key, value in service.request_headers[-1]
                    if key.lower() == "x-pzduel-start-contract"] == [
                        ("x-pzduel-start-contract", "2")]
            operation = engine.submit_ready if method == "POST" else engine.start_status
            try:
                reply = operation("B", lobby, invitation_token=token, start_contract=2)
                replies.append(reply)
                return reply
            except ActionRefused:
                return 410, {"ok": False, "error": "invitation_expired"}

        def advance(elapsed, go=False):
            def reply():
                assert launches(args) == []
                mono.now = origin + elapsed
                if go:
                    issued = engine.submit_ready("A", lobby)
                    assert issued["go"] and issued["remaining_s"] == budget
                    assert engine.state.start.explicit_ready == {"A": True, "B": True}
                    # Authorize this same invocation even after the arrival window.
                    mono.now += budget
                return current()
            return reply

        service.default = current
        service.gets = [advance(31 if not start_timing else 4), advance(budget),
                        advance(budget + 10, go=True)]
        launcher = build_launcher(ADDRESS, 17271, PASSWORD, MOD_SRC, check=check,
                                  invitation={**INVITATION, "lobby_id": lobby,
                                              **engine.go_timing, "guest_wait_s": 900})

        def run(**options):
            return run_embedded_check(launcher, launcher_code(launcher) if check else "",
                                      tmp_path, service=service, **options)

        done = run(elapsed_clock={"response_POST_s": 130})
        assert done.returncode == 0, (done.stdout, done.stderr)
        saved = (tmp_path / "pz-duel-join.bat").read_bytes()
        assert [call[0] for call in service.calls] == ["POST", "GET", "GET", "GET"]
        assert len(elapsed_events(done, "start")) == 1
        assert elapsed_events(done, "read")[-1]["elapsed"] >= 130
        assert b"Waiting for the host" in done.stdout
        assert b"reopen" not in done.stdout.lower() and b"degraded" not in done.stdout.lower()
        assert [reply["phase"] for reply in replies] == ["readiness"] * 3 + ["arrival"]
        assert [reply["deadline_expired"] for reply in replies] == [False, False, True, True]
        assert replies[2]["remaining_s"] == replies[3]["remaining_s"] == 0
        assert replies[2]["go"] is None and not replies[2]["launch_authorized"]
        go = replies[3]["go"]
        assert go and replies[3]["launch_authorized"]
        assert not engine.state.start.timeout_latched and not engine.state.start.degraded
        assert launches(args) == [f"-nosteam +connect {ADDRESS}:17271 +password {PASSWORD}"]
        assert engine.start_status("B", lobby)["go"] == go
        facts = start_records(path)
        assert [r["data"]["start"] for r in facts] == [
            "ready", "timeout", "ready", "go", "timeout"]
        assert [r["data"]["phase"] for r in facts if r["data"]["start"] == "timeout"] == [
            "readiness", "arrival"]
        with pytest.raises(ActionRefused):
            engine.continue_start(lobby)
        assert start_records(path) == facts
        assert engine._go_delivered == {"A", "B"}
        for _ in range(3):
            engine._match.observe(B="delivered-B")
        assert engine.state.start.degraded_causes == []
        engine._match.enter_phase("over")
        fresh = restart_coordinator(engine, monkeypatch, rematch=True)
        assert fresh != lobby
        done = run()
        assert done.returncode == 1 and len(launches(args)) == 1
        assert (tmp_path / "pz-duel-join.bat").read_bytes() == saved
        assert b"new file" in done.stdout.lower() and b"optional code" in done.stdout.lower()
        assert engine.state.start.explicit_ready == {"A": False, "B": False}


# P9: protected host actions and the service-managed client dispatch.
@pytest.fixture
def local_host(runtime, tmp_path, monkeypatch):
    import shutil
    from service.preflight import MOD_SRC

    runtime.update(go_timeout_s=12, go_poll_s=0.25, go_request_timeout_s=2)
    mono = SimpleNamespace(now=10.0)
    calls = []
    process = SimpleNamespace(poll=lambda: None)
    engine = Engine("real", runtime=runtime, zomboid_dir=tmp_path / "Zomboid",
                    monotonic=lambda: mono.now,
                    client_launcher=lambda *args, **kw: calls.append((args, kw)) or process)
    shutil.copytree(MOD_SRC, engine.zomboid_dir / "mods" / "duelcore")
    monkeypatch.setattr(engine, "_client_install", lambda: (tmp_path / "client", tmp_path))
    engine._change_state(lambda current: setattr(current, "config", {
        "mode": "host", "host_address": "127.0.0.1:17261",
        "host_password": "secret-A", "password": "secret-B",
    }))
    engine._change_state(lambda current: setattr(current, "phase", "lobby"))
    yield engine, mono, calls, process
    engine.shutdown()


@pytest.fixture
def local_observation(local_host, tmp_path):
    engine, mono, _, _ = local_host
    match = CoordinatorMatch(engine, tmp_path / "local-observation", mono)
    yield match
    match.close()


@pytest.mark.parametrize("order", [("A", "B"), ("B", "A")])
@pytest.mark.parametrize("action", ["ready", "open_game"])
def test_p9_local_readiness_orders_without_presence(local_host, order, action):
    from doubles.waiting import wait_until

    engine, mono, calls, process = local_host
    lobby = engine.state.start.lobby_id
    for index, side in enumerate(order):
        if side == "A":
            assert engine.action(action)[0]
        else:
            engine.submit_ready("B", lobby)
        start = engine.snapshot()["start"]
        assert start["explicit_ready"][side]
        assert start["connected"] == {"A": False, "B": False}
        if index == 0:
            assert start["go"] is None and not calls
    wait_until(lambda: len(calls) == 1, what="single local dispatch")
    go = engine.state.start.go
    for _ in range(5):
        engine.snapshot()
        engine.start_status("B", lobby)
        engine.action(action)
    assert engine.state.start.go == go
    assert not engine.snapshot()["start"]["start_eligible"]
    assert len(calls) == 1
    process.poll = lambda: 0
    engine.action(action)
    assert len(calls) == 1


@pytest.mark.parametrize("failure", ["mod", "client"])
def test_p9_failed_preparation_does_not_record_readiness_and_is_retryable(local_host, monkeypatch, failure):
    from service.preflight import MOD_SRC

    engine, mono, calls, process = local_host
    if failure == "mod":
        installed = engine.zomboid_dir / "mods" / "duelcore" / "broken"
        installed.write_text("drift")
    else:
        monkeypatch.setattr(engine, "_client_install", lambda: None)
    ok, message = engine.action("ready")
    assert not ok and "secret-A" not in message
    assert not engine.state.start.explicit_ready["A"]
    assert engine.state.start.go is None and not calls
    if failure == "mod":
        installed.unlink()
    else:
        monkeypatch.setattr(engine, "_client_install", lambda: (MOD_SRC / "client", MOD_SRC))
    assert engine.action("ready")[0]
    assert engine.state.start.explicit_ready["A"]


@pytest.mark.parametrize("barrier", ["preparation", "process", "dispatch"])
@pytest.mark.parametrize("invalidation", ["cancel", "replacement", "timeout"])
def test_p9_delayed_local_work_rechecks_authority(local_host, monkeypatch, barrier, invalidation):
    engine, mono, calls, process = local_host
    lobby = engine.state.start.lobby_id
    engine.submit_ready("B", lobby)
    entered, resume = Event(), Event()
    name = {"preparation": "_prepare_local_client", "process": "_client_alive",
            "dispatch": "_dispatch_local_client"}[barrier]
    original = getattr(engine, name)

    def delayed(*args, **kwargs):
        entered.set()
        assert resume.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(engine, name, delayed)
    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(engine.action, "ready")
        assert entered.wait(5)
        # These operations must remain responsive while file/process work waits.
        assert engine.snapshot()["phase"] == "lobby"
        if invalidation == "cancel":
            assert engine.action("cancel")[0]
        elif invalidation == "replacement":
            with engine.lock:
                engine._open_start()
        else:
            mono.now += 12
            start = engine.snapshot()["start"]
            assert start["deadline_expired"] and not start["timeout_latched"]
        resume.set()
        result.result(5)
    assert len(calls) == int(invalidation == "timeout")
    if invalidation != "timeout":
        assert engine.state.start.go is None
    if barrier == "preparation" and invalidation != "timeout":
        assert not engine.state.start.explicit_ready["A"]


def test_p9_timeout_continuation_renews_same_go_without_relaunch(local_host):
    from doubles.waiting import wait_until

    engine, mono, calls, process = local_host
    assert engine.action("ready")[0]
    mono.now += 12
    assert engine.snapshot()["start"]["deadline_expired"]
    assert calls == []
    # Late readiness issues go automatically, without a degraded cause.
    engine.submit_ready("B", engine.state.start.lobby_id)
    assert engine.state.start.go
    wait_until(lambda: len(calls) == 1, what="late go dispatch")
    go = engine.state.start.go
    deadline = engine.snapshot()["start"]["deadline"]
    for _ in range(2):
        mono.now += 12
        assert engine.snapshot()["start"]["deadline_expired"]
        assert engine.start_status("B", engine.state.start.lobby_id)["launch_authorized"]
        assert not engine.action("continue_start")[0]
        start = engine.snapshot()["start"]
        assert not start["timeout_latched"] and start["remaining_s"] == 0
        assert start["deadline"] == deadline
        assert start["go"] == go and not start["start_eligible"]
        assert len(calls) == 1
    assert engine.state.start.explicit_ready == {"A": True, "B": True}
    assert not engine.state.start.degraded and engine.state.start.degraded_causes == []


def test_p9_referee_has_no_local_readiness_or_launch(local_host):
    engine, mono, calls, process = local_host
    engine._change_state(lambda current: current.config.update(mode="referee"))
    for action in ("ready", "open_game"):
        assert engine.action(action) == (False, "refused, reason: no_local_player")
    assert engine.state.start.explicit_ready == {"A": False, "B": False}
    mono.now += 12
    assert engine.action("continue_start")[0]
    assert engine.state.start.go
    assert not calls and not engine.state.start.explicit_ready["A"]


def test_p9_concurrent_local_actions_dispatch_once(local_host):
    engine, mono, calls, process = local_host
    engine.submit_ready("B", engine.state.start.lobby_id)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: engine.action("ready"), range(16)))
    assert engine.state.start.explicit_ready == {"A": True, "B": True}
    assert len(calls) == 1


@pytest.mark.parametrize("decision", ["cancel", "timeout", "replacement", "connected", "complete"])
def test_p9_native_spawn_has_final_atomic_authority_check(local_host, local_observation, monkeypatch, decision):
    from service import engine as engine_module

    engine, mono, calls, process = local_host
    engine._managed_client_dispatch = True
    engine._client_launcher = engine_module.launch_client
    engine.submit_ready("B", engine.state.start.lobby_id)
    before, resume = Event(), Event()
    real_launch = engine_module.launch_client

    def delayed_launch(*args, **kwargs):
        before.set()
        assert resume.wait(5)
        return real_launch(*args, **kwargs)

    engine._client_launcher = delayed_launch
    monkeypatch.setattr(engine_module, "_spawn_detached", lambda *args: calls.append(args) or process)
    process.wait = lambda timeout: (_ for _ in ()).throw(engine_module.subprocess.TimeoutExpired("client", timeout))
    with ThreadPoolExecutor(1) as pool:
        answer = pool.submit(engine.action, "ready")
        assert before.wait(5)
        if decision == "cancel":
            assert engine.action("cancel")[0]
        elif decision == "replacement":
            with engine.lock:
                engine._open_start()
        elif decision in ("connected", "complete"):
            players = {"A": "manual A"}
            if decision == "complete":
                players["B"] = "manual B"
            local_observation.observe(**players)
        else:
            mono.now += 12
            start = engine.snapshot()["start"]
            assert start["deadline_expired"] and not start["timeout_latched"]
        resume.set()
        assert answer.result(5)[0] is (decision == "timeout")
    assert len(calls) == int(decision == "timeout")
    if decision == "timeout":
        go = engine.state.start.go
        assert not engine.action("continue_start")[0]
        assert engine.state.start.go == go and len(calls) == 1


@pytest.mark.parametrize("waiter", [False, True])
def test_p9_manual_host_connection_prevents_duplicate_local_launch(local_host, local_observation, waiter):
    from doubles.waiting import wait_until

    engine, mono, calls, process = local_host
    lobby = engine.state.start.lobby_id
    if waiter:
        assert engine.action("ready")[0]
    local_observation.observe(A="manual A")
    assert engine.state.start.pending_decision == {"cause": "legacy_bypass", "side": "A"}
    if not waiter:
        assert engine.action("ready")[0]
    engine.submit_ready("B", lobby)
    if waiter:
        engine.continue_start(lobby)
        wait_until(lambda: engine._local_waiter is None, what="connected host stops local waiter")
    else:
        assert engine.action("continue_start")[0]
    assert engine.state.start.go and engine.state.start.implicit_ready["A"]
    assert engine.state.players["A"] == "manual A"
    assert engine.action("ready")[0]
    assert calls == [] and engine._local_launch_go is None


def test_p9_completed_start_never_launches_a_replacement_client(local_host, local_observation):
    engine, mono, calls, process = local_host
    lobby = engine.state.start.lobby_id
    # Ready without local dispatch, then accept manually observed connections.
    engine.submit_ready("A", lobby)
    engine.submit_ready("B", lobby)
    local_observation.observe(A="manual A", B="manual B")
    assert engine.state.start.phase == "complete"
    local_observation.observe(A=None)
    assert engine.action("ready") == (True, "démarrage déjà terminé")
    assert calls == []


@pytest.mark.parametrize("waiter", [False, True])
def test_p9_existing_service_client_receives_go_and_visible_guidance(local_host, local_observation, waiter):
    from doubles.waiting import wait_until

    engine, mono, calls, process = local_host
    # The process survives from the previous lobby, unlike its delivery markers.
    engine._client = process
    with engine.lock:
        engine._open_start()
    lobby = engine.state.start.lobby_id
    if waiter:
        assert engine.action("ready")[0]
        engine.submit_ready("B", lobby)
        wait_until(lambda: engine._local_launch_go is not None, what="existing client receives go")
        wait_until(lambda: engine._local_waiter is None, what="existing client stops local waiter")
    else:
        engine.submit_ready("B", lobby)
        ok, message = engine.action("ready")
        assert ok and "client PZ déjà lancé" in message
    assert engine._local_launch_go == engine.state.start.go
    assert "A" in engine._go_delivered
    assert any("rejoignez 127.0.0.1:17261 depuis celui-ci" in row["msg"]
               for row in engine.snapshot()["logs"])
    local_observation.observe(A="existing client A")
    assert engine.state.start.degraded_causes == []
    assert calls == []


@pytest.mark.parametrize("retry", ["ready", "open_game"])
def test_p9_native_spawn_oserror_leaves_same_go_retryable(local_host, monkeypatch, retry):
    from service import engine as engine_module

    engine, mono, calls, process = local_host
    engine._managed_client_dispatch = True
    engine._client_launcher = engine_module.launch_client
    process.wait = lambda timeout: (_ for _ in ()).throw(engine_module.subprocess.TimeoutExpired("client", timeout))

    def spawn(*args):
        calls.append(args)
        if len(calls) == 1:
            raise OSError(11, "Resource temporarily unavailable")
        return process

    monkeypatch.setattr(engine_module, "_spawn_detached", spawn)
    engine.submit_ready("B", engine.state.start.lobby_id)
    ok, message = engine.action("ready")
    assert not ok and "ne démarre pas" in message
    assert engine._client is None and engine._local_launch_go is None
    assert not engine._client_starting
    assert engine.state.start.explicit_ready == {"A": True, "B": True}
    go = engine.state.start.go
    snapshot = engine.snapshot()
    assert snapshot["local_launch"] == {"error": message, "retryable": True}
    from test_phase3_p9f21 import run_lobby_ui

    [page] = run_lobby_ui([snapshot], ["open-game"])
    assert ">Retry launch</button>" in page["html"]
    assert page["requests"][0]["body"] == {"action": "ready", "lobby_id": snapshot["start"]["lobby_id"]}
    if retry == "open_game":
        mono.now += 12
        assert engine.snapshot()["start"]["deadline_expired"]
        assert not engine.action("continue_start")[0]
    assert engine.action(retry)[0]
    assert engine._client is process and engine._local_launch_go == go
    assert "local_launch" not in engine.snapshot()
    assert engine.state.start.go == go and len(calls) == 2
    assert not engine.action("ready")[0]
    assert len(calls) == 2


def test_p9_local_poll_uses_configured_cadence_without_http(local_host, monkeypatch):
    engine, mono, calls, process = local_host
    lobby = engine.state.start.lobby_id
    waits = []

    def wait(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            return True
        return False

    monkeypatch.setattr(engine._stop, "wait", wait)
    engine._wait_local_start(lobby)
    assert waits == [0.25, 0.25]
    assert calls == []
    assert engine.snapshot()["start"]["go_request_timeout_s"] == 2


def test_p9_local_launch_error_redacts_and_keeps_readiness_and_go(local_host):
    from service.engine import ClientLaunchError

    engine, mono, calls, process = local_host
    def refused(*args, **kwargs):
        calls.append(1)
        raise ClientLaunchError("refused secret-A secret-B")
    engine._client_launcher = refused
    engine.submit_ready("B", engine.state.start.lobby_id)
    ok, message = engine.action("ready")
    assert not ok
    assert "secret-A" not in message and "secret-B" not in message
    assert "à la main" in message
    assert engine.state.start.explicit_ready == {"A": True, "B": True}
    go = engine.state.start.go
    for _ in range(3):
        engine.action("ready")
        engine.snapshot()
    assert len(calls) == 1 and engine.state.start.go == go


def test_p9_local_bypass_needs_protected_continuation(local_host, tmp_path):
    engine, mono, calls, process = local_host
    observation = CoordinatorMatch(engine, tmp_path / "bypass", SimpleNamespace(now=0))
    try:
        observation.observe(B="manual B")
    finally:
        observation.close()
    assert engine.action("ready")[0]
    engine.submit_ready("B", engine.state.start.lobby_id)
    before = engine.snapshot()["start"]
    assert before["explicit_ready"] == {"A": True, "B": True}
    assert before["pending_decision"] == {"cause": "legacy_bypass", "side": "B"}
    assert before["go"] is None and calls == []
    assert engine.action("continue_start")[0]
    start = engine.snapshot()["start"]
    assert start["go"] and start["implicit_ready"]["B"]
    assert start["degraded_causes"] == [{"cause": "legacy_bypass", "side": "B"}]
    assert not start["start_eligible"] and len(calls) == 1
    assert not engine.action("continue_start")[0]
    assert len(calls) == 1


def test_p9_action_polling_and_continuation_journal_are_idempotent(local_host, tmp_path):
    engine, mono, calls, process = local_host
    match = CoordinatorMatch(engine, tmp_path / "action-journal", SimpleNamespace(now=0))
    engine._match = match
    try:
        assert engine.action("ready")[0]
        for _ in range(3):
            assert engine.action("ready")[0]
            engine.snapshot()
        mono.now += 12
        for _ in range(3):
            start = engine.snapshot()["start"]
            assert start["deadline_expired"] and not start["timeout_latched"]
        assert engine.action("continue_start")[0]
        for _ in range(3):
            engine.action("open_game")
            engine.snapshot()
        records = start_records(match._journal.path)
        assert [(r["data"]["start"], r.get("side")) for r in records] == [
            ("ready", "A"), ("timeout", None), ("continue", None), ("go", None)
        ]
        assert len(calls) == 1
        assert "secret-A" not in match._journal.path.read_text()
        assert "secret-B" not in match._journal.path.read_text()
    finally:
        engine._match = None
        match.close()


# P11: the shipped client is a display/acknowledgement surface, including during waiting.


def test_p11_client_executable_source_has_no_player_or_world_controls():
    from doubles.mini_lua import _Parser
    from test_phase3_p9f22 import CLIENT

    def nodes(tree):
        if isinstance(tree, (tuple, list)):
            if isinstance(tree, tuple):
                yield tree
            for child in tree:
                yield from nodes(child)

    parsed = list(nodes(_Parser(CLIENT.read_text(encoding="utf-8")).block()))
    # Inspect function bodies too: a renamed helper must not smuggle in game setters,
    # movement callbacks, a timer, or a different channel. No player methods are needed.
    assert not [node for node in parsed if node and node[0] == "method"]
    invokes = [node[1] for node in parsed if node and node[0] == "invoke"]
    assert set(invokes) <= {
        ("name", "pcall"), ("name", "type"), ("name", "show"), ("name", "reply"),
        ("name", "sendClientCommand"),
        ("index", ("name", "HaloTextHelper"), ("const", "addText")),
        ("index", ("index", ("name", "Events"), ("const", "OnServerCommand")),
         ("const", "Add")),
    }
    strings = {
        node[1] for node in parsed
        if node and node[0] == "const" and isinstance(node[1], str)
    }
    names = {node[1] for node in parsed if node and node[0] == "name"}
    for token in (
        "hold", "hold_time", "release_time", "OnPlayerUpdate", "OnTick", "getTimestampMs",
        "setInvulnerable", "setGodMod", "setZombiesDontAttack", "setInvisible",
        "setIgnoreMovement", "setBlockMovement", "stopMoving", "getStats", "getBodyDamage",
        "setHealth", "setOverallBodyHealth", "RestoreToFullHealth", "getGameTime",
        "setTimeOfDay", "setMultiplier", "setTimeSpeedMultiplier", "setShowPausedMessage",
    ):
        assert token not in strings | names, token


@pytest.mark.parametrize("lang", ["en", "fr"])
def test_p11_truthful_waiting_traverses_server_client_and_acknowledgement(lang):
    from service.announce import DEFAULTS, TEXTS, MatchAnnouncer
    from service.protocol import dump_line
    from test_match import FreezablePlayer
    from test_phase3_p9f22 import HudServer, Screen, Wired

    wired, server, screen = Wired(), HudServer(), Screen()
    screen.player = FreezablePlayer("waiting")
    server.online.append(screen.player)
    wired.sender.on_caps("A", server.lines("caps")[0]["data"])
    announcer = MatchAnnouncer(wired.sender, {**DEFAULTS, "lang": lang})
    announcer.waiting(0, {"A": "waiting", "B": None})
    [command] = wired.commands("A")
    assert command["tone"] == "wait"
    assert wired.commands("B") == [] and wired.chat.said == []
    server.commands += dump_line(command)
    server.paused_pass()
    server.paused_pass()  # A repeated command is not relayed twice.
    [(_, module, kind, args)] = server.relayed
    screen.receive(text=args["text"], tone=args["tone"], seq=args["seq"], module=module, command=kind)
    assert screen.shown == [(screen.player, TEXTS[lang]["waiting"], "[br/]", 200, 200, 200)]
    [(_, _, _, reply)] = screen.replies
    server.client_says(reply["seq"], reply["shown"])
    [result] = server.results()
    assert result == {"seq": command["seq"], "status": "applied", "announce": True}
    wired.sender.on_result("A", result)
    assert wired.sender.channels()["A"]["channel"] == "hud"
    assert wired.sender.delivered and not wired.sender.pending()
    assert list(screen.hooks.items) == ["OnServerCommand"]
    assert screen.player.calls == []
    assert not any((
        screen.player.blocked, screen.player.shielded,
        screen.player.invulnerable, screen.player.invisible,
    ))


@pytest.mark.parametrize("coordinator", [("mock", "host"), ("mock", "referee")], indirect=True)
@pytest.mark.parametrize("first", ["local", "remote"])
def test_p13_mock_ui_readiness_orders_and_duplicate_actions(coordinator, monkeypatch, first):
    from test_phase3_p9f21 import run_lobby_ui

    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    referee = engine.state.config["mode"] == "referee"
    monkeypatch.setattr(engine._match, "shutdown", lambda: True)

    def click(action):
        [result] = run_lobby_ui([engine.snapshot()], [action])
        [request] = result["requests"]
        assert request["path"] == "/api/action"
        return result["html"], engine.action(request["body"]["action"], request["body"])

    initial = run_lobby_ui([engine.snapshot()])[0]["html"]
    assert "Start phase: readiness" in initial
    assert "Remaining: 120 s (service)" in initial
    if referee:
        assert 'data-action="open-game"' not in initial
        assert 'class="primary' not in initial
        actions = ["simulate", "simulate"]
    else:
        assert '>Ready</button>' in initial
        actions = ["open-game", "simulate"] if first == "local" else ["simulate", "open-game"]
    assert click(actions[0])[1][0]
    one = engine.snapshot()
    assert not one["start"]["go"] and not engine._mock_launched
    assert sum(one["start"]["explicit_ready"].values()) == 1
    [result] = run_lobby_ui([one])
    if not referee:
        label = "Waiting for opponent readiness" if first == "local" else "Ready"
        assert f'>{label}</button>' in result["html"]
    if not referee and first == "local":
        assert click("open-game")[1][0]
        assert engine.state.start.go is None and not engine._mock_launched
    assert click(actions[1])[1][0]
    complete = engine.snapshot()
    go = complete["start"]["go"]
    assert go and complete["start"]["connected"] == {"A": True, "B": True}
    [result] = run_lobby_ui([complete])
    assert "Common go: issued" in result["html"]
    if not referee:
        assert 'disabled>Starting the game</button>' in result["html"]
    for _ in range(3):
        if not referee:
            _, (ok, message) = click("open-game")
            assert not ok and "déjà lancé" in message
        engine.snapshot()
        engine.start_status("B", lobby)
    assert engine._mock_launched == {"A", "B"}
    assert engine._client is None
    assert len([r for r in start_records(path) if r["data"]["start"] == "go"]) == 1
    assert click("cancel")[1][0]
    assert engine.snapshot()["start"]["phase"] == "terminated"
    assert engine._mock_launched == set()


@pytest.mark.parametrize("coordinator", [("mock", "host"), ("mock", "referee")], indirect=True)
def test_p13_mock_ui_timeout_partial_arrival_and_continuation(coordinator, monkeypatch):
    from test_phase3_p9f21 import run_lobby_ui

    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    referee = engine.state.config["mode"] == "referee"
    monkeypatch.setattr(engine._match, "shutdown", lambda: True)

    def click(action):
        [result] = run_lobby_ui([engine.snapshot()], [action])
        [request] = result["requests"]
        assert request["path"] == "/api/action"
        return engine.action(request["body"]["action"], request["body"])

    mono.now += 120
    expired = engine.snapshot()
    [result] = run_lobby_ui([expired])
    html = result["html"]
    assert "Still waiting: readiness; missing readiness: A, B" in html
    assert "Force readiness" in html
    assert 'data-action="continue-start"' in html and 'data-action="cancel"' in html
    assert engine._mock_launched == set()
    assert click("continue-start")[0]
    if referee:
        assert click("simulate")[0]
    go = engine.snapshot()["start"]["go"]
    assert go and engine._mock_launched == {"A"}
    partial = engine.snapshot()
    [result] = run_lobby_ui([partial])
    assert "Start phase: arrival" in result["html"]
    assert "Missing connections: B" in result["html"]
    assert "Timeout continuation (readiness; missing: A, B)" in result["html"]
    assert "Remaining: 120 s (service)" in result["html"]
    guest = engine.start_status("B", lobby)
    for key in ("phase", "timeout_latched", "remaining_s"):
        assert guest[key] == partial["start"][key]
    mono.now += 120
    expired = engine.snapshot()
    [result] = run_lobby_ui([expired])
    assert "Still waiting: arrival; missing connections: B" in result["html"]
    assert 'data-action="continue-start"' not in result["html"]
    assert 'data-action="cancel"' in result["html"]
    records = start_records(path)
    [result] = run_lobby_ui([expired], ["continue-start"])
    assert result["requests"] == []  # A stale delegated click sends no continuation.
    assert not engine.action("continue_start")[0]
    assert start_records(path) == records
    assert click("simulate")[0]  # Ordinary late arrival progresses under the same go.
    [result] = run_lobby_ui([engine.snapshot()])
    assert "Degraded start" in result["html"]
    assert "Timeout continuation (readiness; missing: A, B)" in result["html"]
    assert "Timeout continuation (arrival" not in result["html"]
    assert engine.state.start.degraded_causes == [{
        "cause": "timeout_continuation", "phase": "readiness", "missing": ["A", "B"]}]
    assert engine.state.start.go == go
    assert engine._mock_launched == {"A", "B"} and engine._client is None
    records = start_records(path)
    for _ in range(3):
        [result] = run_lobby_ui([engine.snapshot()], ["continue-start"])
        assert result["requests"] == []
        assert not engine.action("continue_start")[0]
    assert start_records(path) == records
    assert len([r for r in records if r["data"]["start"] == "go"]) == 1
    assert click("cancel")[0]
    assert engine.snapshot()["start"]["phase"] == "terminated"


@pytest.mark.parametrize("coordinator", [("mock", "host"), ("mock", "referee")], indirect=True)
def test_p13_mock_ui_bypass_requires_approval_and_keeps_cause(coordinator, monkeypatch):
    from test_phase3_p9f21 import run_lobby_ui

    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    monkeypatch.setattr(engine._match, "shutdown", lambda: True)
    engine._match.observe(A="<ancien>")
    engine.submit_ready("B", lobby)
    snapshot = engine.snapshot()
    [result] = run_lobby_ui([snapshot], ["continue-start"])
    html = result["html"]
    assert "Legacy/manual bypass: A; host decision required" in html
    assert "A — &lt;ancien&gt;: explicit readiness: not ready; approved implicit readiness: no; connected: yes" in html
    assert "Common go: waiting" in html
    assert 'data-action="continue-start"' in html and 'data-action="cancel"' in html
    [request] = result["requests"]
    assert request["body"] == {
        "action": "continue_start", "lobby_id": lobby,
        "decision": {"cause": "legacy_bypass", "side": "A"},
    }
    assert engine.action(request["body"]["action"], request["body"])[0]
    approved = engine.snapshot()
    assert approved["start"]["go"] and not approved["start"]["explicit_ready"]["A"]
    [result] = run_lobby_ui([approved])
    assert "approved implicit readiness: yes; connected: yes" in result["html"]
    assert "Legacy/manual bypass (side A)" in result["html"]
    assert "host decision required" not in result["html"]
    assert 'data-action="continue-start"' not in result["html"]
    records = start_records(path)
    for _ in range(3):
        run_lobby_ui([engine.snapshot()])
    assert start_records(path) == records
    assert engine._mock_launched == set()  # Connected manual A must never be relaunched.
    assert engine._client is None
    assert engine.action("cancel")[0]


def test_p13_normal_go_and_partial_arrival_render_service_snapshots(coordinator):
    from test_phase3_p9f21 import render_lobbies

    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    engine.submit_ready("B", lobby)
    before_arrivals = engine.snapshot()
    engine.start_status("A", lobby)
    mono.now += 30
    engine._match.observe(A="arrived-A")
    partial = engine.snapshot()
    delayed = engine.start_status("B", lobby)
    assert delayed["go"] == before_arrivals["start"]["go"]
    assert delayed["remaining_s"] == partial["start"]["remaining_s"] == 90
    records = start_records(path)
    go_html, partial_html = render_lobbies([before_arrivals, partial])
    assert "Missing connections: A, B" in go_html
    assert "Remaining: 120 s (service)" in go_html
    assert "A — arrived-A: explicit readiness: ready; approved implicit readiness: no; connected: yes" in partial_html
    assert "B: explicit readiness: ready; approved implicit readiness: no; connected: no" in partial_html
    assert "Missing connections: B" in partial_html
    assert "Remaining: 90 s (service)" in partial_html
    for html in (go_html, partial_html):
        assert "Start phase: arrival; Common go: issued" in html
        assert "Once a player connects, their world runs and can injure them before countdown." in html
        assert 'data-action="continue-start"' not in html
        for claim in ("frozen", "invisible", "invulnerable", "protected", "cannot be hurt"):
            assert claim not in html.lower()
        if engine.state.config["mode"] == "host":
            assert 'disabled>Starting the game</button>' in html
            assert html.count('class="primary') == 1
        else:
            assert 'data-action="open-game"' not in html
            assert 'class="primary' not in html
    assert start_records(path) == records and engine._client is None


@pytest.mark.parametrize("coordinator", [("mock", "host"), ("mock", "referee")], indirect=True)
@pytest.mark.parametrize("cause", ["timeout", "bypass"])
def test_p13_ui_cancel_pending_decision_invalidates_without_go(coordinator, monkeypatch, cause):
    from test_phase3_p9f21 import run_lobby_ui

    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    monkeypatch.setattr(engine._match, "shutdown", lambda: True)
    if cause == "timeout":
        mono.now += 120
    else:
        engine._match.observe(B="manual-B")
    [result] = run_lobby_ui([engine.snapshot()], ["cancel"])
    assert 'data-action="continue-start"' in result["html"]
    assert 'data-action="cancel"' in result["html"]
    [request] = result["requests"]
    assert request == {"path": "/api/action", "body": {"action": "cancel", "lobby_id": lobby}}
    assert engine.action(request["body"]["action"], request["body"])[0]
    for _ in range(3):
        state = engine.snapshot()["start"]
        assert state["phase"] == "terminated" and state["go"] is None
        with pytest.raises(ActionRefused):
            engine.start_status("B", lobby)
    assert not engine._mock_launched and engine._client is None
    assert not any(r["data"]["start"] == "go" for r in start_records(path))


# P15: zero external I/O, including resolution and datagrams.
@pytest.mark.parametrize("operation", [
    "getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr", "getnameinfo",
    "getfqdn", "connect", "connect_ex", "sendto", "send", "sendall", "sendmsg", "sendmsg_to", "http",
])
@pytest.mark.parametrize("host", ["192.0.2.1", "192.168.1.1", "gateway.invalid", "2001:db8::1"])
def test_p15_blocks_before_underlying_io(monkeypatch, operation, host):
    import http.client
    import socket
    from conftest import NetworkAccessBlocked, _install_network_guard

    if operation.startswith("sendmsg") and not hasattr(socket.socket, "sendmsg"):
        pytest.skip("sendmsg unavailable on this platform")
    calls = []

    def forbidden(*args, **kwargs):
        calls.append((args, kwargs))
        raise RuntimeError("underlying I/O reached")

    # Install spies BELOW a fresh guard so accidental delegation cannot send traffic.
    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr", "getnameinfo"):
        monkeypatch.setattr(socket, name, forbidden)
    for name in ("connect", "connect_ex", "sendto", "send", "sendall", "sendmsg"):
        if hasattr(socket.socket, name):
            monkeypatch.setattr(socket.socket, name, forbidden)
    monkeypatch.setattr(socket.socket, "getpeername", lambda self: (host, 80))
    _install_network_guard(monkeypatch)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        with pytest.raises(NetworkAccessBlocked, match="network guard"):
            if operation == "http":
                conn = http.client.HTTPConnection(host, timeout=1)
                try:
                    conn.request("GET", "/ready")
                finally:
                    conn.close()
            elif operation in ("connect", "connect_ex"):
                getattr(sock, operation)((host, 80))
            elif operation == "sendto":
                sock.sendto(b"blocked", 0, (host, 80))
            elif operation == "sendmsg":
                sock.sendmsg([b"blocked"])
            elif operation == "sendmsg_to":
                sock.sendmsg([b"blocked"], [], 0, (host, 80))
            elif operation in ("send", "sendall"):
                getattr(sock, operation)(b"blocked")
            elif operation == "getaddrinfo":
                socket.getaddrinfo(host, 80)
            elif operation == "getnameinfo":
                socket.getnameinfo((host, 80), 0)
            else:
                getattr(socket, operation)(host)
    assert calls == []


def test_p15_localhost_resolution_never_uses_a_name_service(monkeypatch):
    import socket
    from conftest import _install_network_guard

    original = socket.getaddrinfo
    calls = []

    def numeric_only(host, port, family=0, type=0, proto=0, flags=0):
        calls.append(host)
        assert host in ("127.0.0.1", "::1")
        assert flags & socket.AI_NUMERICHOST
        return original(host, port, family, type, proto, flags)

    def forbidden(*args, **kwargs):
        pytest.fail("name service reached")

    monkeypatch.setattr(socket, "getaddrinfo", numeric_only)
    for name in ("gethostbyname", "gethostbyname_ex", "gethostbyaddr", "getnameinfo"):
        monkeypatch.setattr(socket, name, forbidden)
    _install_network_guard(monkeypatch)
    for host in ("localhost", "LOCALHOST.", b"localhost", "127.0.0.1"):
        assert socket.getaddrinfo(host, 80, socket.AF_INET)[0][4] == ("127.0.0.1", 80)
        assert socket.gethostbyname(host) == "127.0.0.1"
        assert socket.gethostbyname_ex(host)[2] == ["127.0.0.1"]
        assert socket.gethostbyaddr(host)[2] == ["127.0.0.1"]
        assert socket.getfqdn(host) == "localhost"
    assert socket.gethostbyaddr("::1")[2] == ["::1"]
    assert socket.getnameinfo(("::1", 80), 0) == ("localhost", "http")
    assert socket.getnameinfo(("127.0.0.1", 80), socket.NI_NUMERICHOST | socket.NI_NUMERICSERV) == ("127.0.0.1", "80")
    assert socket.getaddrinfo(b"LOCALHOST.", 80, socket.AF_INET6)[0][4][0] == "::1"
    assert calls


@pytest.mark.parametrize("version,host", [(4, "127.0.0.1"), (4, "localhost"), (6, "::1"), (6, "LOCALHOST.")])
def test_p15_loopback_tcp_http_and_datagrams(version, host):
    import http.client
    from contextlib import ExitStack
    import socket
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    # Use platform constants (AF_INET6 is 23 on Windows).
    family = socket.AF_INET if version == 4 else socket.AF_INET6
    bind_host = "127.0.0.1" if family == socket.AF_INET else "::1"
    with ExitStack() as stack:
        try:
            receiver = stack.enter_context(socket.socket(family, socket.SOCK_DGRAM))
            sender = stack.enter_context(socket.socket(family, socket.SOCK_DGRAM))
            receiver.bind((bind_host, 0))
        except OSError:
            if family == socket.AF_INET6:
                pytest.skip("IPv6 loopback unavailable")
            raise
        receiver.settimeout(2)
        target = (host, receiver.getsockname()[1])
        sender.sendto(b"sendto", target)
        assert receiver.recv(64) == b"sendto"
        assert sender.connect_ex(target) == 0
        sender.send(b"send")
        assert receiver.recv(64) == b"send"
        sender.sendall(b"sendall")
        assert receiver.recv(64) == b"sendall"
        if hasattr(sender, "sendmsg"):
            sender.sendmsg([b"connected"])
            assert receiver.recv(64) == b"connected"
            sender.sendmsg([b"addressed"], [], 0, target)
            assert receiver.recv(64) == b"addressed"

    with socket.socket(family) as listener, socket.socket(family) as client:
        listener.bind((bind_host, 0))
        listener.listen(1)
        client.settimeout(2)
        assert client.connect_ex((host, listener.getsockname()[1])) == 0
        peer, _ = listener.accept()
        with peer:
            client.sendall(b"tcp")
            peer.settimeout(2)
            assert peer.recv(64) == b"tcp"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"loopback")

    class Server(HTTPServer):
        address_family = family

    with Server((bind_host, 0), Handler) as server:
        server.timeout = 2
        worker = Thread(target=server.handle_request)
        worker.start()
        # Bind the client to the listener's family: on Windows a refused IPv4
        # candidate can outlive this IPv6-only server's handle_request timeout.
        connection = http.client.HTTPConnection(
            host, server.server_port, timeout=2, source_address=(bind_host, 0)
        )
        try:
            connection.request("GET", "/start")
            assert connection.getresponse().read() == b"loopback"
        finally:
            connection.close()
            worker.join(3)
        assert not worker.is_alive()


def _p15_prepare_isolated_suite(tmp_path):
    from pathlib import Path
    import conftest

    # Install the underlying I/O spy before pytest_configure installs the guard.
    # Test imports and collection hooks must already be guarded themselves.
    spy = '''
def external(*args, **kwargs):
    Path("external-io").touch()
    raise RuntimeError("underlying I/O reached")
socket.socket.connect = external
'''
    (tmp_path / "conftest.py").write_text(Path(conftest.__file__).read_text() + spy, encoding="utf-8")
    (tmp_path / "pytest.ini").write_text(
        "[pytest]\nmarkers =\n    ordinary: selection witness\n    pz_integration: explicit real game\n",
        encoding="utf-8",
    )


@pytest.mark.parametrize("selection,expected", [
    (None, "skipped"), ("ordinary", "skipped"), ("not pz_integration", "deselected"),
    ("not pz_integration or ordinary", "skipped"),
    ("pz_integration or ordinary", "skipped"),
    ("pz_integration", "passed"), ("pz_integration and ordinary", "passed"),
    pytest.param("pz_integration and ordinary(enabled=True)", "passed",
                 marks=pytest.mark.skipif(pytest.version_tuple < (8, 3),
                                          reason="marker keyword selection requires pytest 8.3")),
    pytest.param("pz_integration or ordinary(enabled=True)", "skipped",
                 marks=pytest.mark.skipif(pytest.version_tuple < (8, 3),
                                          reason="marker keyword selection requires pytest 8.3")),
])
def test_p15_isolated_pytest_default_and_integration_contract(tmp_path, selection, expected):
    import os
    import subprocess

    _p15_prepare_isolated_suite(tmp_path)
    (tmp_path / "test_accidental.py").write_text('''
import socket
import http.client
import pytest
from conftest import external

@pytest.mark.ordinary(enabled=True)
def test_new_accidental_http_request():
    http.client.HTTPConnection("192.0.2.1", timeout=1).request("GET", "/ready")

@pytest.mark.ordinary(enabled=True)
@pytest.mark.pz_integration
def test_real_game_opt_in():
    assert socket.socket.connect is external
''', encoding="utf-8")
    args = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    if selection:
        args += ["-m", selection]
    result = subprocess.run(args, cwd=tmp_path, env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
                            capture_output=True, text=True, timeout=30)
    if expected == "passed":
        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout
    else:
        assert result.returncode == 1, result.stdout + result.stderr
        assert "network guard" in result.stdout
        assert "1 failed" in result.stdout
    assert expected in result.stdout
    assert not (tmp_path / "external-io").exists()


@pytest.mark.parametrize("phase", [
    "import", "collection", "session_setup", "module_setup", "session_teardown", "module_teardown",
])
def test_p15_isolated_guard_covers_collection_and_fixture_lifetimes(tmp_path, phase):
    import os
    import subprocess

    _p15_prepare_isolated_suite(tmp_path)
    request = 'socket.create_connection(("192.0.2.1", 80), timeout=1)'
    source = "import socket\nimport pytest\n\ndef test_ordinary():\n    pass\n"
    if phase == "import":
        source += request + "\n"
    elif phase == "collection":
        with (tmp_path / "conftest.py").open("a", encoding="utf-8") as stream:
            stream.write("\ndef pytest_collection_finish(session):\n    " + request + "\n")
    else:
        scope, timing = phase.split("_")
        body = f"{request}\n    yield" if timing == "setup" else f"yield\n    {request}"
        source += f'\n@pytest.fixture(scope="{scope}", autouse=True)\ndef accidental():\n    {body}\n'
    (tmp_path / "test_accidental.py").write_text(source, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=tmp_path,
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode != 0, result.stdout + result.stderr
    assert "network guard: non-loopback target" in result.stdout + result.stderr
    assert not (tmp_path / "external-io").exists()


def test_p15_integration_exemption_is_restored_between_items(tmp_path):
    import os
    import subprocess

    _p15_prepare_isolated_suite(tmp_path)
    (tmp_path / "test_mixed.py").write_text('''
import socket
import pytest
from conftest import external, NetworkAccessBlocked

@pytest.fixture
def integration_fixture():
    assert socket.socket.connect is external
    yield
    assert socket.socket.connect is external

@pytest.mark.ordinary
def test_before():
    with pytest.raises(NetworkAccessBlocked):
        socket.create_connection(("192.0.2.1", 80), timeout=1)

@pytest.mark.pz_integration
def test_integration(integration_fixture):
    assert socket.socket.connect is external

@pytest.mark.ordinary
def test_after():
    with pytest.raises(NetworkAccessBlocked):
        socket.create_connection(("192.0.2.1", 80), timeout=1)
''', encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "-m", "pz_integration or ordinary"], cwd=tmp_path,
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "3 passed" in result.stdout
    assert not (tmp_path / "external-io").exists()


@pytest.mark.parametrize("expression,expected", [
    ("pz_integration", True), ("(pz_integration and ordinary)", True),
    ("pz_integration and ordinary(enabled=True)", True),
    ("not (not pz_integration)", True), ("not pz_integration", False),
    ("pz_integration or ordinary", False),
    ("pz_integration and ordinary(enabled=False)", False),
    ("pz_integration and custom-mark", False),
    ("pz_integration or __import__('os')", False),
    ("pz_integration and ordinary(**options)", False),
    ("pz_integration and (", False),
])
def test_p15_integration_expression_fails_closed(expression, expected):
    from types import SimpleNamespace
    from conftest import _integration_selected

    marks = [SimpleNamespace(name="pz_integration", kwargs={}),
             SimpleNamespace(name="ordinary", kwargs={"enabled": True})]
    item = SimpleNamespace(get_closest_marker=lambda name: marks[0], iter_markers=lambda: iter(marks))
    config = SimpleNamespace(getoption=lambda name: expression)
    assert _integration_selected(config, item) is expected


@pytest.mark.parametrize("target", [None, "localhost", "127.0.0.1", "192.168.1.1"])
def test_p15_child_discovery_is_doubled_before_spawn(tmp_path, monkeypatch, request, target):
    import socket
    import subprocess
    from contextlib import contextmanager
    from pathlib import Path
    from conftest import NetworkAccessBlocked, fake_service_address

    calls = []
    path = tmp_path / "service.json"
    path.write_text(json.dumps({"upnp_target": None if target is None else [target, 12345]}))
    driver = Path(__file__).parent / "doubles" / "run_service.py"

    def spawn(command, **options):
        calls.append(json.loads(path.read_text()))
        return "child"

    monkeypatch.setattr(subprocess, "Popen", spawn)
    with contextmanager(fake_service_address.__wrapped__)(monkeypatch, request, None):
        command = [sys.executable, str(driver), str(path)]
        if target == "192.168.1.1":
            with pytest.raises(NetworkAccessBlocked, match="network guard"):
                subprocess.Popen(command)
            assert calls == []
            return
        assert subprocess.Popen(command) == "child"
        [config] = calls
        assert config["local_ip"] == "192.168.1.20"
        assert config["upnp_target"][0] == "127.0.0.1"
        if target is None:
            # The fallback is bound and silent, never live SSDP or a random service.
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                with pytest.raises(OSError):
                    probe.bind(tuple(config["upnp_target"]))
    if target is None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind(tuple(config["upnp_target"]))


@pytest.mark.parametrize("argument", [b"-c", 42, None])
def test_p15_other_subprocess_arguments_are_unchanged(monkeypatch, request, argument):
    import subprocess
    from contextlib import contextmanager
    from conftest import fake_service_address

    calls = []
    sentinel = object()

    def spawn(command, **options):
        calls.append((command, options))
        return sentinel

    monkeypatch.setattr(subprocess, "Popen", spawn)
    with contextmanager(fake_service_address.__wrapped__)(monkeypatch, request, None):
        command = ["unrelated-command", argument, "third-argument"]
        assert subprocess.Popen(command, cwd="unchanged") is sentinel
    assert calls == [(command, {"cwd": "unchanged"})]
