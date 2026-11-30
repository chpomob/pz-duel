"""Phase 4 : configuration, projection publique et coordinateur readiness/go."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier, Event
from types import MappingProxyType, SimpleNamespace

import pytest

from service import journal
from service.engine import ActionRefused, Engine, RealMatch
from service.journal import Journal, read_journal
from service.rules import TableError
from service.servers import Redactor
from service.state import MatchState
from test_rules import GO_DEFAULTS, GO_OVERRIDES, INVALID_GO_DURATIONS


def initial_start() -> dict:
    return {
        "phase": "idle",
        "explicit_ready": {"A": False, "B": False},
        "implicit_ready": {"A": False, "B": False},
        "connected": {"A": False, "B": False},
        "go": None,
        "deadline": None,
        "remaining_s": None,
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


@pytest.fixture(params=[("real", "host"), ("real", "referee"),
                        ("mock", "host"), ("mock", "referee")])
def coordinator(request, runtime, tmp_path):
    backend, play_mode = request.param
    wall = SimpleNamespace(now=1_000.0)
    mono = SimpleNamespace(now=10.0)
    engine = Engine(backend, runtime=runtime, clock=lambda: wall.now,
                    monotonic=lambda: mono.now,
                    client_launcher=lambda *a, **kw: pytest.fail("client launched"),
                    server_factory=lambda *a, **kw: pytest.fail("server launched"))
    engine._change_state(lambda current: setattr(current, "config", {
        "mode": play_mode, "host_password": "secret-A", "password": "secret-B"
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
    engine._match.observe(A="returned-A")
    assert engine.snapshot()["start"]["start_eligible"] is True
    assert len(start_records(path)) == 3


@pytest.mark.parametrize("block", ["timeout", "bypass"])
def test_p2_pending_decision_prevents_go_even_with_two_ready(coordinator, block):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    facts = ({"timeout_latched": True, "timeout_missing": ["A", "B"]}
             if block == "timeout" else {
                 "pending_decision": {"cause": "legacy_bypass", "side": "A"}
             })
    engine._change_state(lambda current: setattr(current, "start", replace(current.start, **facts)))
    engine.submit_ready("A", lobby)
    status = engine.submit_ready("B", lobby)
    assert status["go"] is None and status["launch_authorized"] is False
    assert engine.snapshot()["start"]["start_eligible"] is False
    assert [r["data"]["start"] for r in start_records(path)] == ["ready", "ready"]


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
    # Bypass observation/approval belongs to P4; inject its approved fact here.
    engine._change_state(lambda current: setattr(current, "start", replace(
        current.start, implicit_ready={"A": True, "B": False}
    )))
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
