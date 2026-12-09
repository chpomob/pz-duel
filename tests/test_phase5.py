"""Phase 5: detached projections and the legacy-safe start boundary."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from service.engine import ActionRefused, _SideShare
from service.state import MatchState, StartView
from test_guest_launcher import observable_binary  # noqa: F401
from test_phase4 import coordinator, open_coordinator, start_records, start_timing  # noqa: F401
from test_share import (  # noqa: F401
    port_of, ready_body, start_json, start_request, start_share,
)


PUBLIC_KEYS = {
    "phase", "explicit_ready", "implicit_ready", "connected", "go", "deadline",
    "remaining_s", "deadline_expired", "timeout_latched", "timeout_missing",
    "pending_decision", "degraded", "degraded_causes", "lobby_id", "go_poll_s",
    "go_request_timeout_s", "start_eligible",
}
SIDE_KEYS = PUBLIC_KEYS | {"side", "launch_authorized"}
LEGACY_KEYS = SIDE_KEYS - {"deadline_expired"}


@pytest.mark.parametrize("phase", ["idle", "terminated"])
def test_p2_default_and_terminated_projections(phase):
    state = MatchState(start=StartView(phase=phase))
    public = state.to_dict()["start"]
    assert set(public) == PUBLIC_KEYS and len(public) == 17
    assert public["phase"] == phase
    assert public["deadline_expired"] is False
    assert public["timeout_latched"] is False
    assert public["deadline"] is public["remaining_s"] is public["go"] is None
    assert public["lobby_id"] is None and public["timeout_missing"] == []
    assert public["pending_decision"] is None and not public["start_eligible"]
    assert not public["degraded"] and public["degraded_causes"] == []
    assert public["go_poll_s"] == 1 and public["go_request_timeout_s"] == 5
    for key in ("explicit_ready", "implicit_ready", "connected"):
        assert public[key] == {"A": False, "B": False}
    for side in ("A", "B"):
        guest = state.start.for_side(side, launch_authorized=False)
        assert set(guest) == SIDE_KEYS and len(guest) == 19
        assert guest["side"] == side and guest["launch_authorized"] is False
        assert all(guest[key] is False for key in ("explicit_ready", "implicit_ready", "connected"))


def test_p2_detached_side_projection_preserves_readiness_and_conceals_go():
    view = StartView(
        phase="arrival", go="c" * 32, lobby_id="a" * 32,
        explicit_ready={"A": True, "B": False},
        implicit_ready={"A": False, "B": True}, connected={"A": False, "B": True},
        deadline=1120, remaining_s=0, deadline_expired=True,
        timeout_missing=["A"], degraded=True,
        degraded_causes=[{"cause": "legacy_bypass", "side": "B"}],
        pending_decision={"cause": "legacy_bypass", "side": "A"},
    )
    # Undeclared engine data never enters either projection.
    view.token = "secret-token"
    view.password = "secret-password"
    public = view.to_dict()
    assert set(public) == PUBLIC_KEYS
    assert not {"side", "launch_authorized", "token", "password", "config", "invite"} & public.keys()
    for side in ("A", "B"):
        guest = view.for_side(side, launch_authorized=False)
        assert set(guest) == SIDE_KEYS
        assert guest["go"] is None and public["go"] == "c" * 32
        for key in ("explicit_ready", "implicit_ready", "connected"):
            assert guest[key] is public[key][side]
        assert "secret" not in json.dumps(guest)
        guest["timeout_missing"].append("changed")
        guest["degraded_causes"][0]["side"] = "changed"
        guest["pending_decision"]["side"] = "changed"
    public["connected"]["B"] = False
    assert view.connected["B"] is True
    assert view.timeout_missing == ["A"]
    assert view.degraded_causes == [{"cause": "legacy_bypass", "side": "B"}]
    assert view.pending_decision == {"cause": "legacy_bypass", "side": "A"}
    assert view.for_side("B", launch_authorized=True)["go"] == "c" * 32


@pytest.mark.parametrize("expired", [False, True])
@pytest.mark.parametrize("phase", ["arrival", "complete"])
def test_p2_eligibility_uses_current_facts_independently_of_timing(expired, phase):
    view = StartView(phase=phase, go="c" * 32,
                     connected={"A": True, "B": True},
                     explicit_ready={"A": True, "B": True},
                     deadline=1120, remaining_s=0 if expired else 1,
                     deadline_expired=expired)
    assert view.start_eligible() and view.readiness_approved()
    assert replace(view, timeout_latched=True).start_eligible()
    assert not replace(view, go=None).start_eligible()
    assert not replace(view, phase="readiness").start_eligible()
    assert not replace(view, pending_decision={"cause": "legacy_bypass", "side": "B"}).start_eligible()
    for side in ("A", "B"):
        disconnected_explicit = replace(view, connected={**view.connected, side: False})
        assert disconnected_explicit.effective_ready(side)
        assert disconnected_explicit.readiness_approved()
        assert not disconnected_explicit.start_eligible()
    implicit = replace(view, explicit_ready={"A": True, "B": False},
                       implicit_ready={"A": False, "B": True})
    assert implicit.effective_ready("B") and implicit.start_eligible()
    disconnected = replace(implicit, connected={"A": True, "B": False})
    assert disconnected.effective_ready("A") and not disconnected.effective_ready("B")
    assert not disconnected.readiness_approved() and not disconnected.start_eligible()
    assert disconnected.to_dict()["implicit_ready"] == {"A": False, "B": False}
    missing = replace(view, explicit_ready={"A": True, "B": False})
    assert not missing.readiness_approved() and not missing.start_eligible()
    for cause in ({"cause": "legacy_bypass", "side": "B"},
                  {"cause": "timeout_continuation", "phase": "arrival"}):
        assert not replace(missing, degraded_causes=[cause]).start_eligible()
    forced = replace(missing, degraded_causes=[{"cause": "timeout_continuation", "phase": "readiness"}])
    assert forced.readiness_approved() and forced.start_eligible()
    assert forced.explicit_ready["B"] is False


@pytest.mark.parametrize("first", ["A", "B"])
def test_p2_http_defaults_are_legacy_and_engine_defaults_are_current(start_share, first):
    engine, _, match = start_share
    lobby = engine.state.start.lobby_id
    public = engine.snapshot()["start"]
    assert set(public) == PUBLIC_KEYS and len(public) == 17
    assert "secret" not in json.dumps(public)
    second = "B" if first == "A" else "A"
    for side in (first, second):
        for operation in ("status", "ready", "status"):
            reply = start_json(start_request(
                engine, side, "POST" if operation == "ready" else "GET",
                body=ready_body(engine, side) if operation == "ready" else None))
            assert set(reply) == LEGACY_KEYS and len(reply) == 18
            assert reply["side"] == side and reply["timeout_latched"] is False
            assert reply["timeout_missing"] == []
        for method in (engine.submit_ready, engine.start_status):
            current = method(side, lobby)
            assert set(current) == SIDE_KEYS and len(current) == 19
            assert current["deadline_expired"] is False
    assert engine._go_delivered == {second}
    for side in ("A", "B"):
        reply = start_json(start_request(engine, side))
        assert set(reply) == LEGACY_KEYS
        assert reply["launch_authorized"] and reply["go"] == engine.state.start.go
    assert engine._go_delivered == {"A", "B"}
    assert [(r["data"]["start"], r["side"]) for r in start_records(match._journal.path)] == [
        ("ready", first), ("ready", second), ("go", None)]


@pytest.mark.parametrize("side", ["A", "B"])
@pytest.mark.parametrize("phase", ["readiness", "arrival"])
def test_p2_expired_default_http_operations_conceal_authority(start_share, side, phase):
    engine, mono, _ = start_share
    lobby = engine.state.start.lobby_id
    if phase == "arrival":
        engine.submit_ready("A", lobby)
        engine.submit_ready("B", lobby)
    engine._go_delivered.clear()
    mono.now += engine.go_timing["go_timeout_s"]
    for method in ("GET", "POST", "GET"):
        reply = start_json(start_request(
            engine, side, method,
            body=ready_body(engine, side) if method == "POST" else None))
        assert set(reply) == LEGACY_KEYS
        assert reply["phase"] == phase and reply["remaining_s"] == 0
        assert reply["go"] is None and reply["launch_authorized"] is False
        assert reply["timeout_latched"] is False and reply["timeout_missing"] == []
        assert side not in engine._go_delivered


@pytest.mark.parametrize("contract", [1, 2])
@pytest.mark.parametrize("side", ["A", "B"])
@pytest.mark.parametrize("operation", ["submit_ready", "start_status"])
def test_p2_facade_forwards_selection_through_nested_calls_and_journal(
    coordinator, monkeypatch, contract, side, operation,
):
    engine, _, _, path = coordinator
    lobby = open_coordinator(engine)
    facade = _SideShare(engine, side)
    other = "B" if side == "A" else "A"
    engine.submit_ready(other, lobby)
    status = engine.start_status
    calls = []

    def selected_status(*args, **kwargs):
        calls.append(kwargs.get("start_contract"))
        return status(*args, **kwargs)

    monkeypatch.setattr(engine, "start_status", selected_status)
    result = getattr(facade, operation)(start_contract=contract)
    assert calls == [contract]
    assert set(result) == (LEGACY_KEYS if contract == 1 else SIDE_KEYS)
    assert result["explicit_ready"] is (operation == "submit_ready")
    assert len(start_records(path)) == (3 if operation == "submit_ready" else 1)
    # Every facade call without a selector stays legacy, including ready -> status.
    assert set(facade.submit_ready()) == LEGACY_KEYS
    assert set(facade.start_status()) == LEGACY_KEYS
    assert calls[-2:] == [1, 1]


@pytest.mark.parametrize("side", ["A", "B"])
@pytest.mark.parametrize("phase", ["readiness", "arrival"])
@pytest.mark.parametrize("expired_metadata", [False, True])
def test_p2_legacy_expiry_is_active_phase_local_and_precedes_go_delivery(
    coordinator, side, phase, expired_metadata,
):
    engine, _, _, _ = coordinator
    open_coordinator(engine)
    # Exercise the projection boundary independently of P3's coordinator migration.
    with engine.lock:
        start = engine.state.start
        start.phase, start.go = phase, "c" * 32 if phase == "arrival" else None
        start.deadline, start.remaining_s = 1120, 0
        start.deadline_expired = expired_metadata
        start.timeout_missing = ["A", "B"]
        legacy = engine._side_start_status(side, start_contract=1)
        assert set(legacy) == LEGACY_KEYS
        assert legacy["go"] is None and legacy["launch_authorized"] is False
        assert legacy["timeout_latched"] is False and legacy["timeout_missing"] == []
        assert side not in engine._go_delivered
        current = engine._side_start_status(side)
        assert set(current) == SIDE_KEYS
        assert current["launch_authorized"] is (phase == "arrival")
        assert current["go"] == start.go
        assert current["timeout_missing"] == ["A", "B"]
        engine._go_delivered.clear()
        # A fresh arrival window restores old-file eligibility without new authority.
        start.phase, start.go = "arrival", "c" * 32
        start.remaining_s, start.deadline_expired = 120, False
        fresh = engine._side_start_status(side, start_contract=1)
        assert fresh["launch_authorized"] and fresh["go"] == start.go
        assert side in engine._go_delivered
        engine._go_delivered.clear()
        start.phase, start.deadline, start.remaining_s = "complete", None, None
        assert not engine._side_start_status(side, start_contract=1)["launch_authorized"]
        assert side not in engine._go_delivered


@pytest.mark.parametrize("contract", [0, 3, -1, "1", "2", True, False, 1.0, 2.0, None])
@pytest.mark.parametrize("boundary,operation", [
    ("engine", "submit_ready"), ("engine", "start_status"),
    ("engine", "_side_start_status"),
    ("facade", "submit_ready"), ("facade", "start_status"),
])
def test_p2_invalid_contract_does_not_mutate_or_deliver_go(
    coordinator, boundary, operation, contract,
):
    engine, _, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    # A rejected selector must not reconcile expiry, submit readiness or write facts.
    mono.now += engine.go_timing["go_timeout_s"]
    before = engine.state.start.to_dict()
    records = start_records(path)
    target = _SideShare(engine, "B") if boundary == "facade" else engine
    args = () if boundary == "facade" else (
        ("B",) if operation == "_side_start_status" else ("B", lobby)
    )
    with pytest.raises(ValueError, match="start_contract must be the integer 1 or 2"):
        getattr(target, operation)(*args, start_contract=contract)
    assert engine.state.start.to_dict() == before
    assert start_records(path) == records
    assert engine._go_delivered == set()


@pytest.mark.parametrize("contract", [1, 2])
@pytest.mark.parametrize("operation", ["submit_ready", "start_status"])
def test_p2_selected_projection_is_reconstructed_after_journal_expiry(
    coordinator, monkeypatch, contract, operation,
):
    engine, _, mono, _ = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    if operation == "start_status":
        engine.submit_ready("B", lobby)
        with engine.lock:
            engine._queue_start_record("test_writer")
    engine._go_delivered.clear()
    record = engine._match._record_state

    def cross_deadline(*args):
        record(*args)
        if mono.now < engine._arrival_deadline:
            mono.now = engine._arrival_deadline

    monkeypatch.setattr(engine._match, "_record_state", cross_deadline)
    result = getattr(_SideShare(engine, "B"), operation)(start_contract=contract)
    assert set(result) == (LEGACY_KEYS if contract == 1 else SIDE_KEYS)
    assert result["explicit_ready"] is True
    assert result["phase"] == "arrival" and result["remaining_s"] == 0
    if contract == 1:
        assert result["timeout_latched"] is False and result["timeout_missing"] == []
    else:
        # P2 still latches expiry; P3 will populate deadline_expired instead.
        assert result["timeout_latched"] is True
        assert result["timeout_missing"] == ["A", "B"]
        assert result["deadline_expired"] is False
    assert result["go"] is None and result["launch_authorized"] is False
    assert "B" not in engine._go_delivered


@pytest.mark.parametrize("contract", [1, 2])
@pytest.mark.parametrize("operation", ["submit_ready", "start_status"])
def test_p2_selected_facade_rechecks_authority_after_journal(
    coordinator, monkeypatch, contract, operation,
):
    engine, _, _, _ = coordinator
    open_coordinator(engine)
    facade = _SideShare(engine, "B")
    flush = engine._flush_start_records

    def invalidate(**kwargs):
        flush(**kwargs)
        with engine.lock:
            engine._invalidate_start("cancel")

    monkeypatch.setattr(engine, "_flush_start_records", invalidate)
    from service.guest_launcher import LauncherRefused
    with pytest.raises(LauncherRefused):
        getattr(facade, operation)(start_contract=contract)
    assert engine._go_delivered == set()
    with pytest.raises(ActionRefused):
        engine.start_status("B", "stale", start_contract=contract)


@pytest.mark.parametrize("side", ["A", "B"])
@pytest.mark.parametrize("check", [False, True], ids=["direct", "checked"])
def test_p2_generated_gate_fast_path_against_real_share(
    start_share, side, check, tmp_path, observable_binary,
):
    from doubles.launcher_check import StartService, observable_client
    from service.guest_launcher import build_launcher
    from service.preflight import MOD_SRC
    from test_guest_launcher import ADDRESS, PASSWORD, execute_gate, launches

    engine, _, match = start_share
    lobby = engine.state.start.lobby_id
    token = engine._share_token_a if side == "A" else engine._share_token
    listener = engine._share_a if side == "A" else engine._share
    port = port_of(listener)
    args = observable_client(tmp_path, observable_binary)
    engine.submit_ready("B" if side == "A" else "A", lobby)
    launcher = build_launcher(ADDRESS, 17271, PASSWORD, MOD_SRC, check=check, invitation={
        "side": side, "lobby_id": lobby, "token": token, **engine.go_timing,
        "ready_url": f"http://{ADDRESS}:{port}/{token}/ready",
        "status_url": f"http://{ADDRESS}:{port}/{token}/start",
    })
    # Existing harness substitutes only loopback URLs; the generated gate is untouched.
    service = SimpleNamespace(origin=f"http://127.0.0.1:{port}")
    service.launcher = lambda raw: StartService.launcher(service, raw)
    done = execute_gate(launcher, tmp_path, service)
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert launches(args) == [f"-nosteam +connect {ADDRESS}:17271 +password {PASSWORD}"]
    assert engine.state.start.explicit_ready == {"A": True, "B": True}
    assert side in engine._go_delivered
    assert sum(r["data"]["start"] == "go" for r in start_records(match._journal.path)) == 1
