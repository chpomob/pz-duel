"""Phase 5: detached projections, legacy-safe status and informative phase deadlines."""

from __future__ import annotations

import base64
import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier, Event, get_ident
from types import SimpleNamespace

import pytest

from doubles.start_projection import LaggingStartProjection
from service.engine import ActionRefused, Engine, _SideShare
from service.journal import read_journal
from service.state import MatchState, StartView
from service.servers import write_ini
from test_contract import Lobby
from test_match import Duel, L_S, MS, PLAYERS, SIDES, p12_resolve_arrivals
from test_snapshots import WAIT_S, engine_rig  # noqa: F401
from test_guest_launcher import legacy_generator, observable_binary  # noqa: F401
from test_phase4 import (  # noqa: F401
    coordinator, local_host, local_observation, open_coordinator, restart_coordinator,
    start_records, start_timing,
)
from test_share import (  # noqa: F401
    port_of, raw, ready_body, split_answer, start_json, start_request, start_share,
)


PUBLIC_KEYS = {
    "phase", "explicit_ready", "implicit_ready", "connected", "go", "deadline",
    "remaining_s", "deadline_expired", "timeout_latched", "timeout_missing",
    "pending_decision", "degraded", "degraded_causes", "lobby_id", "go_poll_s",
    "go_request_timeout_s", "start_eligible",
}
SIDE_KEYS = PUBLIC_KEYS | {"side", "launch_authorized"}
LEGACY_KEYS = SIDE_KEYS - {"deadline_expired"}


@pytest.mark.parametrize("coordinator", [("mock", "host"), ("mock", "referee")], indirect=True)
@pytest.mark.parametrize("completed", [False, True])
def test_p14_deferred_mock_arrival_preserves_current_presence(coordinator, monkeypatch, completed):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine._mock_participants.update(("A", "B"))
    engine.submit_ready("A", lobby)
    go = engine.submit_ready("B", lobby)["go"]
    entered, release = Event(), Event()
    change_state = engine._change_state

    def delayed(change, **scope):
        if scope.get("lobby_id") == lobby:
            entered.set()
            assert release.wait(WAIT_S)
        return change_state(change, **scope)

    with monkeypatch.context() as patch:
        patch.setattr(engine, "_change_state", delayed)
        with ThreadPoolExecutor(1) as pool:
            arrival = pool.submit(engine._advance_mock_start, lobby)
            try:
                assert entered.wait(WAIT_S)
                engine._match.observe(A="current-A", **({"B": "current-B"} if completed else {}))
                if completed:
                    engine._match.observe(B=None)
                mono.now += 130
                assert engine.snapshot()["players"]["A"] == "current-A"
            finally:
                release.set()
            arrival.result(WAIT_S)
    public = engine.snapshot()
    assert public["players"]["A"] == "current-A"
    assert public["players"]["B"] == (None if completed else "joueur B (sim)")
    assert public["start"]["go"] == go
    assert public["start"]["phase"] == "complete"
    assert public["start"]["deadline"] is None
    assert not public["start"]["deadline_expired"]
    facts = start_records(path)
    assert sum(r["data"]["start"] == "timeout" for r in facts) == (0 if completed else 1)
    for _ in range(12):
        engine._advance_mock_start(lobby)
    assert engine.snapshot()["players"] == public["players"]
    assert engine._mock_launched == {"A", "B"}
    assert len([r for r in engine.state.logs if "après go (simulé)" in r["msg"]]) == 2
    dropped = [r for r in engine.state.logs if "arrivée simulée de" in r["msg"]]
    assert len(dropped) == int(completed)
    if completed:
        assert dropped[0]["level"] == "warn"
        assert "arrivée simulée de B ignorée" in dropped[0]["msg"]
        assert "reconnexion manuelle ou annulation requise" in dropped[0]["msg"]


@pytest.mark.parametrize("coordinator", [("mock", "host"), ("mock", "referee")], indirect=True)
@pytest.mark.parametrize("boundary", ["before_advance", "after_advance"])
def test_p14_old_mock_pump_cannot_cancel_or_advance_rematch(coordinator, monkeypatch, boundary):
    engine, wall, mono, path = coordinator
    entered, release = Event(), Event()
    advance = engine._advance_mock_start
    running = []
    monkeypatch.setattr(engine, "_open_invite", lambda _: None)
    for phase in ("_phase_preflight", "_phase_starting", "_phase_contract"):
        monkeypatch.setattr(engine, phase, lambda: None)
    monkeypatch.setattr(engine, "_phase_running", lambda *args: running.append(args))
    monkeypatch.setattr(engine, "_sleep", lambda seconds: True)

    def delayed(lobby):
        if boundary == "after_advance":
            advance(lobby)
        entered.set()
        assert release.wait(WAIT_S)
        if boundary == "before_advance":
            advance(lobby)

    monkeypatch.setattr(engine, "_advance_mock_start", delayed)
    with ThreadPoolExecutor(1) as pool:
        pump = pool.submit(engine._run)
        try:
            assert entered.wait(WAIT_S)
            old = engine.state.start.lobby_id
            engine._match.enter_phase("over")
            new = restart_coordinator(engine, monkeypatch, rematch=True)
            assert new != old
            mono.now += 120
            fresh = engine.state.start.to_dict()
            # Stop an obsolete loop deterministically if it tries a second pump pass.
            monkeypatch.setattr(engine, "_sleep", lambda seconds: False)
        finally:
            release.set()
        pump.result(WAIT_S)
    assert engine.state.start.to_dict() == fresh
    assert engine.state.phase == "lobby" and running == []
    assert engine._mock_participants == engine._mock_launched == set()
    assert engine._local_launch_go is None
    assert not any(r["data"]["lobby_id"] == new for r in start_records(path))


@pytest.mark.parametrize("coordinator", [("mock", "host"), ("mock", "referee")], indirect=True)
def test_p14_old_mock_cleanup_waiting_for_journal_preserves_new_invitation(coordinator, monkeypatch):
    engine, wall, mono, path = coordinator
    old = open_coordinator(engine)
    entered, release = Event(), Event()
    flush = engine._flush_start_records

    def delayed_flush(*, wait=False):
        if not entered.is_set():
            entered.set()
            assert release.wait(WAIT_S)
        return flush(wait=wait)

    monkeypatch.setattr(engine, "_flush_start_records", delayed_flush)
    with ThreadPoolExecutor(1) as pool:
        cleanup = pool.submit(engine._cancel_state, lobby_id=old)
        try:
            assert entered.wait(WAIT_S)
            new = restart_coordinator(engine, monkeypatch)
            assert new != old
            tokens = (engine._share_token_a, engine._share_token)
            assert tokens[1]
            fresh = engine.snapshot()
        finally:
            release.set()
        cleanup.result(WAIT_S)
    assert (engine._share_token_a, engine._share_token) == tokens
    assert engine.snapshot() == fresh
    assert engine.start_status("B", new, invitation_token=tokens[1])["lobby_id"] == new


@pytest.mark.parametrize("coordinator", [("mock", "host"), ("mock", "referee")], indirect=True)
@pytest.mark.parametrize("start_timing", [{"go_poll_s": 0.25}], indirect=True)
def test_p14_mock_countdown_waits_for_current_presence_without_reopening_arrival(coordinator, monkeypatch):
    from queue import Queue

    engine, wall, mono, path = coordinator
    engine._change_state(lambda current: current.config.update(duration_s=60))
    ticks, waits = Queue(), Queue()
    monkeypatch.setattr(engine, "_open_invite", lambda _: None)

    def sleep(seconds):
        waits.put(seconds)
        return ticks.get(timeout=WAIT_S)

    monkeypatch.setattr(engine, "_sleep", sleep)
    with ThreadPoolExecutor(1) as pool:
        pump = pool.submit(engine._phase_lobby)
        try:
            assert waits.get(timeout=WAIT_S) == engine.go_timing["go_poll_s"]
            lobby = engine.state.start.lobby_id
            assert engine.action("simulate_join" if engine._referee() else "ready")[0]
            assert engine.action("simulate_join")[0]
            go = engine.state.start.go
            ticks.put(True)
            assert waits.get(timeout=WAIT_S) == 1
            assert engine.state.phase == "countdown"
            assert engine.snapshot()["clock"]["countdown"] == 3
            name = engine.state.players["B"]
            engine._match.observe(A=engine.state.players["A"], B=None)
            mono.now += 130
            ticks.put(True)
            assert waits.get(timeout=WAIT_S) == engine.go_timing["go_poll_s"]
            start = engine.snapshot()["start"]
            assert start["phase"] == "complete" and start["deadline"] is None
            assert not start["deadline_expired"] and not start["start_eligible"]
            assert start["go"] == go
            assert engine.snapshot()["clock"]["countdown"] == 3
            assert not any(r["data"]["start"] == "timeout" for r in start_records(path))
            engine._match.observe(B=name)
            ticks.put(True)
            assert waits.get(timeout=WAIT_S) == 1
            assert engine.snapshot()["clock"]["countdown"] == 2
            ticks.put(True)
            assert waits.get(timeout=WAIT_S) == 1
            assert engine.snapshot()["clock"]["countdown"] == 1
            ticks.put(True)
            assert pump.result(WAIT_S) == lobby

            # A disconnect after the final countdown tick must also hold running.
            engine._match.observe(A=engine.state.players["A"], B=None)
            run = pool.submit(engine._phase_running, lobby)
            assert waits.get(timeout=WAIT_S) == engine.go_timing["go_poll_s"]
            assert engine.state.phase == "countdown"
            engine._match.observe(B=name)
            ticks.put(True)
            assert waits.get(timeout=WAIT_S) == 1
            assert engine.state.phase == "running"
            assert engine._mock_launched == {"A", "B"}
            assert engine._local_launch_go == (None if engine._referee() else go)
        finally:
            ticks.put(False)
            pump.result(WAIT_S)
            if "run" in locals():
                run.result(WAIT_S)


@pytest.mark.parametrize("coordinator", [("mock", "host"), ("mock", "referee")], indirect=True)
def test_p14_mock_pump_journals_expiration_without_participants(coordinator, monkeypatch):
    from queue import Queue

    engine, wall, mono, path = coordinator
    ticks, waits = Queue(), Queue()
    monkeypatch.setattr(engine, "_open_invite", lambda _: None)

    def sleep(seconds):
        waits.put(seconds)
        return ticks.get(timeout=WAIT_S)

    monkeypatch.setattr(engine, "_sleep", sleep)
    with ThreadPoolExecutor(1) as pool:
        pump = pool.submit(engine._phase_lobby)
        try:
            assert waits.get(timeout=WAIT_S) == engine.go_timing["go_poll_s"]
            lobby = engine.state.start.lobby_id
            mono.now += 130
            ticks.put(True)
            assert waits.get(timeout=WAIT_S) == engine.go_timing["go_poll_s"]
            # Inspect disk before any read/action can flush the pump's pending facts.
            facts = start_records(path)
            assert [r["data"] for r in facts] == [{
                "start": "timeout", "lobby_id": lobby, "phase": "readiness", "missing": ["A", "B"],
            }]
            assert engine.state.start.deadline_expired
            assert engine.state.start.pending_decision is None
            assert not engine.state.start.degraded and not engine._mock_launched
        finally:
            ticks.put(False)
            pump.result(WAIT_S)


@pytest.mark.parametrize("coordinator", [("mock", "host"), ("mock", "referee")], indirect=True)
@pytest.mark.parametrize("termination", ["cancel", "rematch", "shutdown"])
def test_p14_mock_final_countdown_tick_rechecks_lifecycle(coordinator, monkeypatch, termination):
    from queue import Queue

    engine, wall, mono, path = coordinator
    engine._change_state(lambda current: current.config.update(duration_s=60))
    ticks, waits = Queue(), Queue()
    monkeypatch.setattr(engine, "_open_invite", lambda _: None)
    monkeypatch.setattr(engine._match, "shutdown", lambda: True)

    def sleep(seconds):
        waits.put(seconds)
        return ticks.get(timeout=WAIT_S)

    monkeypatch.setattr(engine, "_sleep", sleep)
    with ThreadPoolExecutor(1) as pool:
        pump = pool.submit(engine._phase_lobby)
        try:
            assert waits.get(timeout=WAIT_S) == engine.go_timing["go_poll_s"]
            old = engine.state.start.lobby_id
            assert engine.action("simulate_join" if engine._referee() else "ready")[0]
            assert engine.action("simulate_join")[0]
            for _ in range(3):
                ticks.put(True)
                assert waits.get(timeout=WAIT_S) == 1
            if termination == "rematch":
                engine._match.enter_phase("over")
                restart_coordinator(engine, monkeypatch, rematch=True)
                fresh = engine.state.to_dict()
            elif termination == "shutdown":
                assert engine.shutdown()
            else:
                for _ in range(12):
                    assert engine.action("cancel")[0]
        finally:
            # A completed sleep can race with invalidation at its last instant.
            ticks.put(True)
            assert pump.result(WAIT_S) is None
    if termination == "rematch":
        assert engine.state.to_dict() == fresh
    else:
        assert engine.state.phase == "idle"
        assert engine.state.start.lobby_id is None
    invalidations = [r for r in read_journal(path).records
                     if r["data"].get("start_invalidated") and r["data"]["lobby_id"] == old]
    assert len(invalidations) == 1
    assert engine._mock_launched == engine._mock_participants == set()
    assert engine._local_launch_go is None


@pytest.mark.parametrize("coordinator", [("mock", "host"), ("mock", "referee")], indirect=True)
@pytest.mark.parametrize("manual_sides", [("A",), ("A", "B")])
def test_p14_mock_late_readiness_still_requires_each_real_bypass_approval(coordinator, manual_sides):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    players = {side: f"manual-{side}" for side in manual_sides}
    engine._match.observe(**players)
    mono.now += 130
    assert engine.action("simulate_join" if engine._referee() else "ready")[0]
    assert engine.action("simulate_join")[0]
    waiting = engine.snapshot()["start"]
    assert waiting["deadline_expired"] and waiting["explicit_ready"] == {"A": True, "B": True}
    assert waiting["go"] is None and not engine._mock_launched
    assert waiting["pending_decision"] == {"cause": "legacy_bypass", "side": "A"}
    barrier = Barrier(12)

    def approve(_):
        barrier.wait(WAIT_S)
        return engine.action("continue_start")[0]

    with ThreadPoolExecutor(12) as pool:
        results = list(pool.map(approve, range(12)))
    assert sum(results) == len(manual_sides)
    public = engine.snapshot()
    assert public["start"]["go"] and public["start"]["start_eligible"]
    assert public["start"]["pending_decision"] is None
    assert public["start"]["degraded_causes"] == [
        {"cause": "legacy_bypass", "side": side} for side in manual_sides]
    assert all(public["players"][side] == players[side] for side in manual_sides)
    assert engine._mock_launched == set(("A", "B")) - set(manual_sides)
    assert engine._local_launch_go is None and engine._client is None
    facts = start_records(path)
    assert [(r["side"], r["data"]["cause"]) for r in facts if r["data"]["start"] == "continue"] == [
        (side, "bypass_continuation") for side in manual_sides]
    assert sum(r["data"]["start"] == "go" for r in facts) == 1
    assert sum(r["data"]["start"] == "timeout" for r in facts) == 1


@pytest.mark.parametrize("coordinator", [("mock", "host"), ("mock", "referee")], indirect=True)
@pytest.mark.parametrize("elapsed", [10, 130])
@pytest.mark.parametrize("actual_delivery", [False, True])
def test_p14_mock_post_go_manual_arrival_keeps_guest_authority_and_never_relaunches_host(
    coordinator, elapsed, actual_delivery,
):
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    if not engine._referee():
        engine._prepare_local(lobby)
    engine.submit_ready("A", lobby)
    issued = engine.submit_ready("B", lobby)
    go, deadline = issued["go"], issued["deadline"]
    if actual_delivery:
        engine.start_status("A", lobby)
    mono.now += elapsed
    engine._match.observe(A="manual-A")
    public = engine.snapshot()["start"]
    assert public["pending_decision"] is None
    assert public["deadline"] == deadline and public["remaining_s"] == max(0, 120 - elapsed)
    assert public["deadline_expired"] is (elapsed >= 120)
    causes = [] if actual_delivery else [{"cause": "legacy_bypass", "side": "A"}]
    assert public["degraded_causes"] == causes
    assert engine.start_status("B", lobby)["go"] == go
    assert engine.start_status("B", lobby)["launch_authorized"]
    for _ in range(12):
        engine._match.observe(A="manual-A")
        engine._advance_mock_start(lobby)
        assert not engine.action("continue_start")[0]
    assert not engine._mock_launched and engine._local_launch_go is None
    # In referee mode A is already present; the first simulated participant is
    # admitted for A, then B, without replacing or launching the manual player.
    assert engine.action("simulate_join")[0]
    if engine._referee():
        assert engine.action("simulate_join")[0]
    public = engine.snapshot()
    assert public["start"]["go"] == go and public["start"]["start_eligible"]
    assert public["start"]["degraded_causes"] == causes
    assert public["players"]["A"] == "manual-A"
    assert engine._mock_launched == {"B"} and engine._local_launch_go is None
    facts = start_records(path)
    assert sum(r["data"]["start"] == "bypass" for r in facts) == (0 if actual_delivery else 1)
    assert not any(r["data"]["start"] == "continue" for r in facts)
    assert sum(r["data"]["start"] == "go" for r in facts) == 1


@pytest.mark.parametrize("contract", [1, 2])
@pytest.mark.parametrize("side", ["A", "B"])
@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize("phase", ["readiness", "arrival", "complete"])
def test_p7_http_exact_selected_fields_and_types(start_share, contract, side, method, phase):
    engine, _, match = start_share
    lobby = engine.state.start.lobby_id
    if phase != "readiness":
        engine.submit_ready("A", lobby)
        engine.submit_ready("B", lobby)
    if phase == "complete":
        engine.start_status("A", lobby)
        match.observe(A="arrived-A", B="arrived-B")
    headers = {} if contract == 1 else {"x-pzduel-start-contract": "2"}
    reply = start_json(start_request(
        engine, side, method, headers=headers,
        body=ready_body(engine, side) if method == "POST" else None))
    assert set(reply) == (LEGACY_KEYS if contract == 1 else SIDE_KEYS)
    assert len(reply) == (18 if contract == 1 else 19)
    assert reply["side"] == side and reply["lobby_id"] == lobby
    assert re.fullmatch("[0-9a-f]{32}", reply["lobby_id"])
    assert reply["phase"] == phase
    for key in ("explicit_ready", "implicit_ready", "connected", "timeout_latched",
                "degraded", "start_eligible", "launch_authorized"):
        assert type(reply[key]) is bool
    assert reply["explicit_ready"] is (method == "POST" or phase != "readiness")
    assert reply["connected"] is (phase == "complete")
    assert reply["implicit_ready"] is False and reply["timeout_latched"] is False
    assert reply["start_eligible"] is (phase == "complete")
    assert reply["launch_authorized"] is (phase == "arrival")
    if phase == "arrival":
        assert reply["go"] == engine.state.start.go
        assert re.fullmatch("[0-9a-f]{32}", reply["go"])
    else:
        assert reply["go"] is None
    for key in ("go_poll_s", "go_request_timeout_s"):
        assert type(reply[key]) in (int, float) and math.isfinite(reply[key]) and reply[key] > 0
        assert reply[key] == engine.go_timing[key]
    for key in ("deadline", "remaining_s"):
        if phase == "complete":
            assert reply[key] is None
        else:
            assert type(reply[key]) in (int, float) and math.isfinite(reply[key]) and reply[key] > 0
    assert reply["timeout_missing"] == [] and reply["degraded_causes"] == []
    assert reply["pending_decision"] is None and reply["degraded"] is False
    if contract == 2:
        assert reply["deadline_expired"] is False
    public = engine.snapshot()["start"]
    assert set(public) == PUBLIC_KEYS
    for key in ("explicit_ready", "implicit_ready", "connected"):
        assert set(public[key]) == {"A", "B"}
        assert all(type(value) is bool for value in public[key].values())
        assert public[key][side] is reply[key]


@pytest.mark.parametrize("selection", [
    "", "1", "3", "02", "+2", "2.0", "two", "2, 2", "2 ",
    "2\r\nX-PZDuel-Start-Contract: 2", "2\r\nx-pzduel-start-contract: 1",
])
@pytest.mark.parametrize("side", ["A", "B"])
@pytest.mark.parametrize("phase", ["readiness", "arrival"])
@pytest.mark.parametrize("method,suffix,operation", [
    ("GET", "start", "start_status"), ("POST", "ready", "submit_ready"),
])
def test_p7_invalid_http_contract_never_calls_engine(
    start_share, monkeypatch, selection, side, phase, method, suffix, operation,
):
    engine, mono, match = start_share
    if phase == "arrival":
        lobby = engine.state.start.lobby_id
        engine.submit_ready("A", lobby)
        engine.submit_ready("B", lobby)
        engine._go_delivered.clear()
    # Even an expired window must remain unreconciled by a rejected selection.
    mono.now += engine.go_timing["go_timeout_s"]
    before = engine.state.start.to_dict()
    facts = start_records(match._journal.path)
    calls = []
    original = getattr(engine, operation)

    def watched(*args, **kwargs):
        calls.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(engine, operation, watched)
    token = engine._share_token_a if side == "A" else engine._share_token
    listener = engine._share_a if side == "A" else engine._share
    body = json.dumps(ready_body(engine, side)).encode() if method == "POST" else b""
    head = (f"{method} /{token}/{suffix} HTTP/1.1\r\nHost: x\r\n"
            f"X-PZDuel-Start-Contract: {selection}\r\n"
            f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n").encode()
    answer = raw(port_of(listener), head + body)
    code, headers, response = split_answer(answer)
    assert code == 400
    assert b"Cache-Control: no-store" in headers and b"Content-Type: application/json" in headers
    assert json.loads(response) == {"ok": False, "error": "invalid_contract"}
    assert calls == []
    assert engine.state.start.to_dict() == before
    assert start_records(match._journal.path) == facts
    assert engine._go_delivered == set()
    assert token.encode() not in answer


@pytest.mark.parametrize("side", ["A", "B"])
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_p7_concealed_legacy_go_preserves_post_go_bypass(start_share, side, method):
    engine, mono, match = start_share
    other = "B" if side == "A" else "A"
    selected = {"X-PZDuel-Start-Contract": "2"}
    start_json(start_request(engine, side, "POST", body=ready_body(engine, side)))
    issued = start_json(start_request(
        engine, other, "POST", body=ready_body(engine, other), headers=selected))
    go, deadline = issued["go"], issued["deadline"]
    assert engine._go_delivered == {other}
    mono.now += engine.go_timing["go_timeout_s"] + 10
    hidden = start_json(start_request(
        engine, side, method, body=ready_body(engine, side) if method == "POST" else None))
    assert hidden["remaining_s"] == 0 and hidden["go"] is None
    assert not hidden["launch_authorized"] and engine._go_delivered == {other}
    for _ in range(3):
        match.observe(**{side: "manual-arrival"})
    current = start_json(start_request(engine, other, headers=selected))
    assert set(current) == SIDE_KEYS and current["deadline_expired"] is True
    assert current["launch_authorized"] and current["go"] == go
    assert current["deadline"] == deadline and current["remaining_s"] == 0
    assert current["pending_decision"] is None and current["degraded"] is True
    assert current["degraded_causes"] == [{"cause": "legacy_bypass", "side": side}]
    facts = start_records(match._journal.path)
    bypasses = [r for r in facts if r["data"]["start"] == "bypass"]
    assert len(bypasses) == 1 and bypasses[0]["side"] == side
    assert bypasses[0]["data"]["cause"] == "legacy_bypass"
    with pytest.raises(ActionRefused):
        engine.continue_start(engine.state.start.lobby_id)
    assert start_records(match._journal.path) == facts
    assert engine._local_launch_go is None
    match.observe(**{other: "other-arrival"})
    assert engine.state.start.phase == "complete" and engine.state.start.start_eligible()


@pytest.mark.parametrize("contract", [1, 2])
@pytest.mark.parametrize("operation", ["submit_ready", "start_status"])
@pytest.mark.parametrize("termination", ["expiry", "cancel", "rematch", "shutdown"])
def test_p7_http_journal_wait_rechecks_selection_and_current_authority(
    start_share, monkeypatch, contract, operation, termination,
):
    engine, mono, match = start_share
    lobby = engine.state.start.lobby_id
    engine.submit_ready("A", lobby)
    if operation == "start_status":
        engine.submit_ready("B", lobby)
        mono.now += engine.go_timing["go_timeout_s"]
    engine._go_delivered.clear()
    entered, release = Event(), Event()
    record = match._record_state
    target_fact = "go" if operation == "submit_ready" else "timeout"

    def delayed(data, side=None):
        if data.get("start") == target_fact:
            entered.set()
            assert release.wait(WAIT_S)
        record(data, side)

    monkeypatch.setattr(match, "_record_state", delayed)
    method = "POST" if operation == "submit_ready" else "GET"
    headers = {} if contract == 1 else {"X-PZDuel-Start-Contract": "2"}
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(start_request, engine, "B", method, headers=headers,
                              body=ready_body(engine) if method == "POST" else None)
        try:
            assert entered.wait(WAIT_S)
            assert not pending.done()
            # A disk writer cannot prevent reading the admitted current state.
            public = engine.snapshot()["start"]
            assert public["lobby_id"] == lobby and public["go"]
            assert engine._go_delivered == set()
            if termination == "expiry":
                mono.now = engine._arrival_deadline
            elif termination == "cancel":
                engine._cancel_state()
                engine._cancel_state()
            elif termination == "shutdown":
                assert engine.shutdown()
            else:
                engine._close_share()
                with engine.lock:
                    engine._invalidate_start("rematch")
                match.enter_phase("contract")
                match.enter_phase("lobby")
                engine._share_token, engine._share_token_a = "e" * 32, "d" * 32
                engine._open_share()
        finally:
            release.set()
        result = start_json(pending.result(timeout=WAIT_S), 200 if termination == "expiry" else 410)
    if termination == "expiry":
        assert set(result) == (LEGACY_KEYS if contract == 1 else SIDE_KEYS)
        assert result["remaining_s"] == 0
        assert result["launch_authorized"] is (contract == 2)
        assert result["go"] == (public["go"] if contract == 2 else None)
        assert engine._go_delivered == ({"B"} if contract == 2 else set())
        assert result["timeout_missing"] == (["A", "B"] if contract == 2 else [])
        if contract == 2:
            assert result["deadline_expired"] is True
    else:
        assert result == {"ok": False, "error": "invitation_expired"}
        assert engine._go_delivered == set()
        assert not any(engine.state.start.explicit_ready.values())
        assert engine.state.start.go is None and not engine.state.start.deadline_expired
        assert engine.state.start.degraded_causes == []
        assert engine._local_launch_go is None
        all_facts = [json.loads(line) for line in match._journal.path.read_text().splitlines()]
        invalidations = [r for r in all_facts if r.get("data", {}).get("start_invalidated")]
        assert len(invalidations) == 1 and invalidations[0]["data"]["lobby_id"] == lobby
        if termination == "rematch":
            assert engine.state.start.lobby_id != lobby
            fresh = start_json(start_request(engine, headers=headers))
            assert fresh["go"] is None and not fresh["explicit_ready"]
    assert all(r["data"]["lobby_id"] == lobby for r in start_records(match._journal.path))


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
        assert result["timeout_latched"] is False
        assert result["timeout_missing"] == ["A", "B"]
        assert result["deadline_expired"] is True
    assert result["launch_authorized"] is (contract == 2)
    assert bool(result["go"]) is (contract == 2)
    assert ("B" in engine._go_delivered) is (contract == 2)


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
        "guest_wait_s": engine.guest_wait_s,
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


@pytest.fixture
def launcher_share_gate(start_share, legacy_generator, tmp_path, observable_binary, monkeypatch):
    """The real listener/coordinator and generated bytes; only service time moves."""
    from doubles.launcher_check import run_embedded_check
    from service.share import ShareHandler
    from test_guest_launcher import (
        ADDRESS, LEGACY_INVITATION, PASSWORD, frozen_legacy_launcher, launches,
    )
    from doubles.launcher_check import observable_client

    engine, mono, match = start_share
    origin = mono.now
    gate = SimpleNamespace(calls=[], headers=[], before=lambda method, index: None)
    gate.args = observable_client(tmp_path, observable_binary)
    gate.at = lambda elapsed: setattr(mono, "now", origin + elapsed)
    gate.engine, gate.match, gate.origin = engine, match, origin
    gate.lobby = engine.state.start.lobby_id
    handle = ShareHandler._start_operation

    def observe_headers(handler, operation):
        gate.headers.append(handler.headers.get_all("X-PZDuel-Start-Contract", []))
        return handle(handler, operation)

    monkeypatch.setattr(ShareHandler, "_start_operation", observe_headers)
    for listener in (engine._share, engine._share_a):
        facade = listener._httpd.engine
        for name, method in (("submit_ready", "POST"), ("start_status", "GET")):
            actual = getattr(facade, name)

            def observed(*, start_contract=1, actual=actual, method=method):
                entry = {"method": method, "contract": start_contract, "received": time.monotonic()}
                gate.calls.append(entry)
                gate.before(method, len(gate.calls) - 1)
                entry["elapsed"] = mono.now - origin
                try:
                    entry["reply"] = actual(start_contract=start_contract)
                    return entry["reply"]
                except Exception:
                    entry["refused"] = True
                    raise

            monkeypatch.setattr(facade, name, observed)

    def freeze(check, side="B", *, legacy=True):
        from service.guest_launcher import build_launcher, launcher_code

        listener = engine._share_a if side == "A" else engine._share
        token = engine._share_token_a if side == "A" else engine._share_token
        port = port_of(listener)
        invitation = {
            **LEGACY_INVITATION, "side": side, "lobby_id": gate.lobby, "token": token,
            "ready_url": f"http://{ADDRESS}:{port}/{token}/ready",
            "status_url": f"http://{ADDRESS}:{port}/{token}/start",
        }
        gate.contract = 1 if legacy else 2
        gate.legacy = legacy
        if legacy:
            gate.raw = frozen_legacy_launcher(legacy_generator, invitation,
                                              f"http://127.0.0.1:{port}", check)
            gate.code = legacy_generator.launcher_code(gate.raw) if check else ""
        else:
            from doubles.launcher_check import StartService
            from service.preflight import MOD_SRC

            emitted = build_launcher(ADDRESS, 17271, PASSWORD, MOD_SRC, check=check,
                                     invitation={**invitation, "guest_wait_s": 900})
            gate.raw = StartService.launcher(SimpleNamespace(origin=f"http://127.0.0.1:{port}"),
                                             emitted)
            gate.code = launcher_code(gate.raw) if check else ""
        gate.expected_args = f"-nosteam +connect {ADDRESS}:17271 +password {PASSWORD}"
        return gate.raw

    def unchanged(raw):
        assert raw == gate.raw
        return raw

    def run(**options):
        before = time.monotonic()
        done = run_embedded_check(gate.raw, gate.code, tmp_path, service=gate,
                                  unchanged=gate.legacy, timeout_s=20, **options)
        assert (tmp_path / "pz-duel-join.bat").read_bytes() == gate.raw
        # Service elapsed time never relaxes the old file's polling/request limits.
        assert time.monotonic() - before < LEGACY_INVITATION["go_timeout_s"]
        assert all(call["contract"] == gate.contract for call in gate.calls)
        assert gate.headers == [([] if gate.legacy else ["2"]) for _ in gate.calls]
        for call in gate.calls:
            if "reply" in call:
                assert set(call["reply"]) == (LEGACY_KEYS if gate.legacy else SIDE_KEYS)
                assert len(call["reply"]) == (18 if gate.legacy else 19)
        return done

    gate.freeze, gate.run = freeze, run
    gate.launcher = unchanged
    gate.launches = lambda: launches(gate.args)
    return gate


@pytest.mark.parametrize("start_share", [120], indirect=True)
@pytest.mark.parametrize("side", ["A", "B"])
@pytest.mark.parametrize("check", [False, True])
def test_p11_old_fast_path_is_exact_legacy_and_launches_once(launcher_share_gate, side, check):
    gate = launcher_share_gate
    other = "A" if side == "B" else "B"
    gate.engine.submit_ready(other, gate.lobby)
    gate.freeze(check, side)
    done = gate.run()
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert gate.launches() == [gate.expected_args]
    # Original fast path can use go from POST without a status GET.
    assert [call["method"] for call in gate.calls] == ["POST"]
    assert gate.calls[0]["reply"]["launch_authorized"]
    assert gate.engine._go_delivered == {side}
    gate.match.observe(**{side: "delivered-arrival"})
    assert gate.engine.state.start.degraded_causes == []
    assert gate.engine.state.start.pending_decision is None
    assert sum(r["data"]["start"] == "go" for r in start_records(gate.match._journal.path)) == 1


@pytest.mark.parametrize("start_share", [120], indirect=True)
@pytest.mark.parametrize("check", [False, True])
def test_p11_old_pending_119_receives_late_go_in_fresh_arrival(launcher_share_gate, check):
    gate = launcher_share_gate
    gate.freeze(check)

    def advance(method, index):
        assert gate.launches() == []
        if index == 1:
            gate.at(119)
        elif index == 2:
            gate.at(130)
            issued = gate.engine.submit_ready("A", gate.lobby)
            assert issued["go"] and issued["remaining_s"] == 120

    gate.before = advance
    done = gate.run()
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert gate.launches() == [gate.expected_args]
    assert [call["method"] for call in gate.calls] == ["POST", "GET", "GET"]
    assert [call["elapsed"] for call in gate.calls] == [0, 119, 130]
    assert [call["reply"]["remaining_s"] for call in gate.calls] == [120, 1, 120]
    assert all(call["reply"]["go"] is None for call in gate.calls[:2])
    assert gate.calls[2]["reply"]["go"] == gate.engine.state.start.go
    assert gate.engine._arrival_deadline == gate.origin + 250
    assert gate.engine._go_delivered == {"A", "B"}
    # Actual old sleeps run unchanged; two polls fit the original 481-poll cap.
    assert all(b["received"] - a["received"] >= .25
               for a, b in zip(gate.calls, gate.calls[1:]))
    assert b"Waiting for the host" in done.stdout
    assert b"reopen" not in done.stdout.lower()
    facts = start_records(gate.match._journal.path)
    assert [r["data"]["start"] for r in facts] == ["ready", "timeout", "ready", "go"]
    gate.match.observe(A="arrived-A", B="arrived-B")
    assert gate.engine.state.start.phase == "complete"
    assert gate.engine.state.start.start_eligible()
    assert gate.engine.state.start.degraded_causes == []


@pytest.mark.parametrize("start_share", [120], indirect=True)
@pytest.mark.parametrize("check", [False, True])
def test_p11_new_file_waits_through_both_expirations_against_real_share(launcher_share_gate, check):
    from test_guest_launcher import elapsed_events

    gate = launcher_share_gate
    gate.freeze(check, legacy=False)

    def advance(method, index):
        assert gate.launches() == []
        if index == 1:
            gate.at(119)
        elif index == 2:
            gate.at(120)
        elif index == 3:
            gate.at(130)
            issued = gate.engine.submit_ready("A", gate.lobby)
            assert issued["go"] and issued["remaining_s"] == 120
            gate.at(250)

    gate.before = advance
    done = gate.run(elapsed_clock={"response_POST_s": 130})
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert gate.launches() == [gate.expected_args]
    assert [call["method"] for call in gate.calls] == ["POST", "GET", "GET", "GET"]
    assert [call["elapsed"] for call in gate.calls] == [0, 119, 120, 250]
    replies = [call["reply"] for call in gate.calls]
    assert [reply["deadline_expired"] for reply in replies] == [False, False, True, True]
    assert [reply["remaining_s"] for reply in replies] == [120, 1, 0, 0]
    assert [reply["launch_authorized"] for reply in replies] == [False, False, False, True]
    assert replies[-1]["go"] == gate.engine.state.start.go
    assert gate.engine._arrival_deadline == gate.origin + 250
    assert len(elapsed_events(done, "start")) == 1
    assert elapsed_events(done, "read")[-1]["elapsed"] == 130.5
    assert [event["timeout"] for event in elapsed_events(done, "response")] == [2] * 4
    assert b"Waiting for the host" in done.stdout
    assert b"reopen" not in done.stdout.lower() and b"degraded" not in done.stdout.lower()
    assert gate.engine._go_delivered == {"A", "B"}
    for _ in range(3):
        gate.match.observe(B="delivered-after-expiry")
    assert gate.engine.state.start.degraded_causes == []
    gate.match.observe(A="delivered-A")
    assert gate.engine.state.start.start_eligible()
    facts = start_records(gate.match._journal.path)
    assert [r["data"]["start"] for r in facts] == [
        "ready", "timeout", "ready", "go", "timeout"]


@pytest.mark.parametrize("start_share", [120], indirect=True)
@pytest.mark.parametrize("check", [False, True])
def test_p11_old_expired_readiness_exits_then_same_file_retry_succeeds(launcher_share_gate, check):
    gate = launcher_share_gate
    saved = gate.freeze(check)
    gate.before = lambda method, index: gate.at((0, 119, 120)[index])
    done = gate.run()
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert gate.launches() == [] and gate.engine._go_delivered == set()
    assert [call["reply"]["remaining_s"] for call in gate.calls] == [120, 1, 0]
    assert gate.calls[-1]["reply"]["go"] is None
    assert not gate.calls[-1]["reply"]["launch_authorized"]
    assert b"reopen this file" in done.stdout.lower()
    assert b"new file" not in done.stdout.lower()
    gate.at(130)
    issued = gate.engine.submit_ready("A", gate.lobby)
    assert issued["go"] and issued["remaining_s"] == 120
    assert gate.engine._arrival_deadline == gate.origin + 250
    gate.at(131)
    # The first subprocess has terminated: advancing service time cannot resume it.
    assert len(gate.calls) == 3 and gate.launches() == []
    assert gate.engine._go_delivered == {"A"}
    gate.before = lambda method, index: None
    retry = gate.run()
    assert retry.returncode == 0, (retry.stdout, retry.stderr)
    assert gate.raw == saved and gate.launches() == [gate.expected_args]
    assert [call["method"] for call in gate.calls] == ["POST", "GET", "GET", "POST"]
    assert gate.calls[-1]["reply"]["go"] == issued["go"]
    assert gate.calls[-1]["reply"]["remaining_s"] == 119
    assert gate.engine._go_delivered == {"A", "B"}
    facts = start_records(gate.match._journal.path)
    assert sum(r["data"]["start"] == "go" for r in facts) == 1
    assert sum(r["data"]["start"] == "ready" and r["side"] == "B" for r in facts) == 1


@pytest.mark.parametrize("start_share", [120], indirect=True)
@pytest.mark.parametrize("check", [False, True])
def test_p11_old_arrival_reply_at_250_conceals_go_and_preserves_bypass(launcher_share_gate, check):
    gate = launcher_share_gate
    gate.freeze(check)

    def advance(method, index):
        if index == 1:
            gate.at(119)
        elif index == 2:
            gate.at(130)
            gate.engine.submit_ready("A", gate.lobby)
            gate.at(250)

    gate.before = advance
    done = gate.run()
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert gate.launches() == []
    assert [call["elapsed"] for call in gate.calls] == [0, 119, 250]
    expired = gate.calls[-1]["reply"]
    assert expired["phase"] == "arrival" and expired["remaining_s"] == 0
    assert expired["go"] is None and not expired["launch_authorized"]
    go, deadline = gate.engine.state.start.go, gate.engine.state.start.deadline
    assert go and gate.engine._arrival_deadline == gate.origin + 250
    assert gate.engine._go_delivered == {"A"}
    for _ in range(3):
        gate.match.observe(B="manual-undelivered-B")
    current = gate.engine.start_status("A", gate.lobby)
    assert current["go"] == go and current["deadline"] == deadline
    assert current["launch_authorized"] and current["remaining_s"] == 0
    assert current["pending_decision"] is None
    assert current["degraded_causes"] == [{"cause": "legacy_bypass", "side": "B"}]
    gate.match.observe(A="delivered-A")
    assert gate.engine.state.start.start_eligible()
    facts = start_records(gate.match._journal.path)
    assert sum(r["data"]["start"] == "bypass" for r in facts) == 1
    assert sum(r["data"]["start"] == "go" for r in facts) == 1
    assert gate.launches() == []


@pytest.mark.parametrize("start_share", [120], indirect=True)
@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("termination", ["cancelled", "replaced"])
def test_p11_old_pending_file_cannot_launch_after_invalidation(launcher_share_gate, check, termination):
    gate = launcher_share_gate
    saved = gate.freeze(check)
    credentials = dict(gate.engine.state.config)

    def invalidate(method, index):
        if index == 1:
            with gate.engine.lock:
                if termination == "cancelled":
                    gate.engine._invalidate_start("cancel")
                else:
                    gate.engine._open_start()

    gate.before = invalidate
    done = gate.run()
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert b"new file" in done.stdout.lower() and b"optional code" in done.stdout.lower()
    assert gate.launches() == [] and gate.raw == saved
    assert [call["method"] for call in gate.calls] == ["POST", "GET"]
    assert gate.calls[-1]["refused"]
    assert gate.engine._go_delivered == set() and gate.engine.state.start.go is None
    assert gate.engine.state.config == credentials
    if termination == "replaced":
        assert gate.engine.state.start.lobby_id != gate.lobby
        assert gate.engine.state.start.explicit_ready == {"A": False, "B": False}


@pytest.mark.parametrize("wall_shift", [-3600, 0, 3600])
@pytest.mark.parametrize("first", [None, "A", "B"])
def test_p3_expiration_snapshot_is_once_only_and_independent_of_wall_clock(
    coordinator, wall_shift, first,
):
    engine, wall, mono, path = coordinator
    mono.now = 0
    lobby = open_coordinator(engine)
    if first:
        mono.now = 10
        engine.submit_ready(first, lobby)
    wall.now += wall_shift
    missing = [side for side in ("A", "B") if side != first]
    for elapsed in (119, 120, 120, 240):
        mono.now = elapsed
        status = engine.start_status("A", lobby)
        public = engine.snapshot()["start"]
        assert status["deadline"] == public["deadline"] == 1120
        assert status["remaining_s"] == max(0, 120 - elapsed)
        assert status["deadline_expired"] is (elapsed >= 120)
        assert status["timeout_latched"] is False
        assert status["pending_decision"] is None
        assert status["timeout_missing"] == (missing if elapsed >= 120 else [])
        assert not status["degraded"] and status["degraded_causes"] == []
        assert status["go"] is None and not status["launch_authorized"]
    timeouts = [r["data"] for r in start_records(path) if r["data"]["start"] == "timeout"]
    assert timeouts == [{"start": "timeout", "lobby_id": lobby,
                         "phase": "readiness", "missing": missing}]


@pytest.mark.parametrize("first", ["A", "B"])
def test_p3_late_ready_and_arrival_have_independent_windows_and_ordered_facts(coordinator, first):
    engine, _, mono, path = coordinator
    mono.now = 0
    lobby = open_coordinator(engine)
    other = "B" if first == "A" else "A"
    mono.now = 10
    engine.submit_ready(first, lobby)
    mono.now = 130
    delivered = engine.submit_ready(other, lobby)
    go = delivered["go"]
    assert go and delivered["launch_authorized"]
    assert delivered["deadline"] == 1250 and delivered["remaining_s"] == 120
    assert not delivered["deadline_expired"] and delivered["timeout_missing"] == []
    assert not delivered["degraded"] and delivered["pending_decision"] is None
    for _ in range(12):
        for side in (first, other):
            assert engine.submit_ready(side, lobby)["go"] == go
            assert engine.start_status(side, lobby)["go"] == go
        assert engine.snapshot()["start"]["go"] == go
    mono.now = 250
    barrier = Barrier(12)

    def read(index):
        barrier.wait(timeout=5)
        return engine.start_status("A", lobby) if index % 2 else engine.snapshot()["start"]

    with ThreadPoolExecutor(max_workers=12) as pool:
        statuses = list(pool.map(read, range(12)))
    assert all(s["deadline_expired"] and not s["timeout_latched"] for s in statuses)
    assert all(s["timeout_missing"] == ["A", "B"] for s in statuses)
    mono.now = 390
    assert engine.start_status("B", lobby)["go"] == go
    assert engine.start_status("B", lobby)["deadline"] == 1250
    engine._match.observe(A="late-A")
    partial = engine.snapshot()["start"]
    assert partial["connected"] == {"A": True, "B": False}
    assert partial["timeout_missing"] == ["A", "B"]
    engine._match.observe(B="late-B")
    complete = engine.snapshot()["start"]
    assert complete["phase"] == "complete" and complete["start_eligible"]
    assert complete["deadline"] is complete["remaining_s"] is None
    assert not complete["deadline_expired"] and complete["timeout_missing"] == []
    facts = start_records(path)
    assert [(r["data"]["start"], r["side"]) for r in facts] == [
        ("ready", first), ("timeout", None), ("ready", other),
        ("go", None), ("timeout", None)]
    assert [(r["data"]["phase"], r["data"]["missing"]) for r in facts
            if r["data"]["start"] == "timeout"] == [
        ("readiness", [other]), ("arrival", ["A", "B"])]
    assert all(r["data"]["lobby_id"] == lobby for r in facts)


@pytest.mark.parametrize("complete_early", [False, True])
def test_p3_go_at_150_has_arrival_deadline_270_and_durable_completion(coordinator, complete_early):
    engine, _, mono, path = coordinator
    mono.now = 0
    lobby = open_coordinator(engine)
    mono.now = 10
    engine.submit_ready("A", lobby)
    mono.now = 150
    go = engine.submit_ready("B", lobby)["go"]
    engine.start_status("A", lobby)
    assert engine.snapshot()["start"]["deadline"] == 1270
    mono.now = 269 if complete_early else 270
    engine._match.observe(A="arrived-A", B="arrived-B")
    public = engine.snapshot()["start"]
    assert public["phase"] == "complete" and public["go"] == go
    assert public["deadline"] is public["remaining_s"] is None
    assert not public["deadline_expired"] and public["timeout_missing"] == []
    assert engine._readiness_deadline is engine._arrival_deadline is None
    # Completion remains final across countdown presence changes and the old deadline.
    engine._match.enter_phase("countdown")
    engine._match.observe(A=None)
    mono.now = 390
    public = engine.snapshot()["start"]
    assert public["phase"] == "complete" and not public["start_eligible"]
    assert public["deadline"] is public["remaining_s"] is None
    assert not public["deadline_expired"] and public["timeout_missing"] == []
    assert not engine._side_start_status("A")["launch_authorized"]
    engine._match.observe(A="returned-A")
    assert engine.snapshot()["start"]["start_eligible"]
    assert not engine._side_start_status("A")["launch_authorized"]
    timeouts = [r["data"]["phase"] for r in start_records(path)
                if r["data"]["start"] == "timeout"]
    assert timeouts == (["readiness"] if complete_early else ["readiness", "arrival"])


@pytest.mark.parametrize("implicit_side", ["A", "B"])
@pytest.mark.parametrize("disconnected", [False, True])
def test_p3_approved_implicit_readiness_requires_presence_after_expiration(
    coordinator, implicit_side, disconnected,
):
    engine, _, mono, path = coordinator
    mono.now = 0
    lobby = open_coordinator(engine)
    other = "B" if implicit_side == "A" else "A"
    mono.now = 10
    engine._match.observe(**{implicit_side: "manual-player"})
    engine.continue_start(lobby)
    if disconnected:
        engine._match.observe(**{implicit_side: None})
    mono.now = 130
    result = engine.submit_ready(other, lobby)
    assert bool(result["go"]) is (not disconnected)
    assert result["implicit_ready"] is False  # status belongs to the explicit side
    timeouts = [r["data"] for r in start_records(path) if r["data"]["start"] == "timeout"]
    assert len(timeouts) == 1
    assert timeouts[0]["missing"] == (["A", "B"] if disconnected else [other])
    if disconnected:
        assert result["deadline_expired"] and result["remaining_s"] == 0
        engine._match.observe(**{implicit_side: "returned-player"})
        result = engine.start_status(other, lobby)
    assert result["go"] and result["remaining_s"] == 120
    assert not result["deadline_expired"] and result["timeout_missing"] == []
    assert result["degraded_causes"] == [{"cause": "legacy_bypass", "side": implicit_side}]
    assert [r["data"]["start"] for r in start_records(path)].count("go") == 1
    assert [r["data"]["start"] for r in start_records(path)].count("continue") == 1


def test_p3_readiness_can_expire_with_no_missing_sides_while_bypass_is_pending(coordinator):
    engine, _, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine._match.observe(A="manual-A")
    engine.submit_ready("A", lobby)
    engine.submit_ready("B", lobby)
    before = engine.snapshot()["start"]
    mono.now += 120
    for _ in range(12):
        status = engine.start_status("B", lobby)
        assert status["deadline_expired"] and status["timeout_missing"] == []
        assert not status["timeout_latched"] and status["go"] is None
        assert status["pending_decision"] == before["pending_decision"]
        assert status["degraded_causes"] == before["degraded_causes"]
    timeouts = [r["data"] for r in start_records(path) if r["data"]["start"] == "timeout"]
    assert len(timeouts) == 1 and timeouts[0]["missing"] == []
    assert timeouts[0]["phase"] == "readiness"


@pytest.mark.parametrize("wall_shift", [-3600, 3600])
def test_p3_partial_late_arrival_keeps_authority_and_original_window(coordinator, wall_shift):
    engine, wall, mono, path = coordinator
    mono.now = 0
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    wall.now += wall_shift
    go = engine.submit_ready("B", lobby)["go"]
    engine.start_status("A", lobby)
    assert engine.snapshot()["start"]["deadline"] == 1120
    mono.now = 110
    engine._match.observe(A="on-time-A")
    partial = engine.snapshot()["start"]
    assert partial["remaining_s"] == 10 and not partial["start_eligible"]
    wall.now -= 2 * wall_shift
    mono.now = 120
    for _ in range(12):
        status = engine.start_status("B", lobby)
        assert status["go"] == go and status["launch_authorized"]
        assert status["deadline"] == 1120 and status["remaining_s"] == 0
        assert status["deadline_expired"] and status["timeout_missing"] == ["B"]
    mono.now = 130
    engine._match.observe(B="late-B")
    complete = engine.snapshot()["start"]
    assert complete["go"] == go and complete["phase"] == "complete"
    assert complete["start_eligible"] and complete["pending_decision"] is None
    assert complete["deadline"] is complete["remaining_s"] is None
    assert not complete["deadline_expired"] and complete["timeout_missing"] == []
    assert not complete["degraded"] and complete["degraded_causes"] == []
    facts = start_records(path)
    assert [r["data"]["start"] for r in facts] == ["ready", "ready", "go", "timeout"]
    assert facts[-1]["data"]["phase"] == "arrival"
    assert facts[-1]["data"]["missing"] == ["B"]


@pytest.mark.parametrize("late_side", ["A", "B"])
@pytest.mark.parametrize("readiness_source", ["explicit", "approved_implicit"])
def test_p3_readiness_force_uses_current_missing_sides_after_timeout(
    coordinator, late_side, readiness_source,
):
    engine, _, mono, path = coordinator
    mono.now = 0
    lobby = open_coordinator(engine)
    implicit = readiness_source == "approved_implicit"
    bypass = {"cause": "legacy_bypass", "side": late_side}
    if implicit:
        # Approval survives disconnection, but implicit readiness requires presence.
        mono.now = 10
        engine._match.observe(**{late_side: "manual-player"})
        approved = engine.continue_start(lobby)
        assert approved["implicit_ready"][late_side] and approved["go"] is None
        engine._match.observe(**{late_side: None})
    mono.now = 120
    expired = engine.start_status(late_side, lobby)
    assert expired["timeout_missing"] == ["A", "B"]
    mono.now = 130
    if implicit:
        engine._match.observe(**{late_side: "returned-player"})
        late = engine.start_status(late_side, lobby)
        assert late["implicit_ready"] and not late["explicit_ready"]
    else:
        late = engine.submit_ready(late_side, lobby)
    assert late["timeout_missing"] == ["A", "B"]
    assert late["deadline_expired"] and late["go"] is None
    missing_side = "B" if late_side == "A" else "A"
    explicit_ready = {side: not implicit and side == late_side for side in ("A", "B")}
    implicit_ready = {side: implicit and side == late_side for side in ("A", "B")}
    public = engine.snapshot()["start"]
    assert public["explicit_ready"] == explicit_ready
    assert public["implicit_ready"] == implicit_ready
    assert public["pending_decision"] is None
    assert public["deadline"] == 1120 and public["remaining_s"] == 0
    assert public["connected"] == {
        side: implicit and side == late_side for side in ("A", "B")
    }

    continued = engine.continue_start(lobby)
    cause = {"cause": "timeout_continuation", "phase": "readiness", "missing": [missing_side]}
    assert continued["go"] and continued["phase"] == "arrival"
    assert continued["deadline"] == 1250 and continued["remaining_s"] == 120
    assert not continued["deadline_expired"] and continued["timeout_missing"] == []
    assert continued["degraded"]
    assert continued["degraded_causes"] == ([bypass] if implicit else []) + [cause]
    assert continued["pending_decision"] is None
    assert continued["explicit_ready"] == explicit_ready
    assert continued["implicit_ready"] == implicit_ready
    facts = start_records(path)
    prefix = [("bypass", late_side), ("continue", late_side)] if implicit else []
    assert [(r["data"]["start"], r["side"]) for r in facts] == prefix + [
        ("timeout", None),
    ] + ([] if implicit else [("ready", late_side)]) + [("continue", None), ("go", None)]
    assert facts[len(prefix)]["data"] == {
        "start": "timeout", "lobby_id": lobby, "phase": "readiness", "missing": ["A", "B"]}
    assert facts[-2]["data"] == {"start": "continue", "lobby_id": lobby, **cause}
    assert all(r["data"]["lobby_id"] == lobby for r in facts)
    with pytest.raises(ActionRefused):
        engine.continue_start(lobby)
    assert start_records(path) == facts


def test_p3_readiness_timeout_snapshot_survives_late_readiness_until_go(coordinator):
    engine, _, mono, path = coordinator
    lobby = open_coordinator(engine)
    mono.now += 120
    status = engine.submit_ready("A", lobby)
    assert status["explicit_ready"] and status["deadline_expired"]
    assert status["timeout_missing"] == ["A", "B"]
    assert engine.snapshot()["start"]["explicit_ready"] == {"A": True, "B": False}
    for _ in range(12):
        assert engine.submit_ready("A", lobby)["timeout_missing"] == ["A", "B"]
    assert [r["data"]["start"] for r in start_records(path)] == ["timeout", "ready"]
    assert engine.submit_ready("B", lobby)["timeout_missing"] == []
    assert [r["data"]["start"] for r in start_records(path)] == [
        "timeout", "ready", "ready", "go"]


@pytest.mark.parametrize("operation", ["submit_ready", "start_status"])
def test_p3_journal_discovered_expiration_rechecks_lifecycle_before_delivering_go(
    coordinator, monkeypatch, operation,
):
    engine, _, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    if operation == "start_status":
        engine.submit_ready("B", lobby)
        with engine.lock:
            engine._queue_start_record("test_writer")
    engine._go_delivered.clear()
    record = engine._match._record_state

    def cross_deadline_then_invalidate(data, side=None):
        record(data, side)
        if data.get("start") == "timeout":
            with engine.lock:
                engine._invalidate_start("cancel")
        elif engine._arrival_deadline is not None:
            mono.now = engine._arrival_deadline

    monkeypatch.setattr(engine._match, "_record_state", cross_deadline_then_invalidate)
    with pytest.raises(ActionRefused):
        getattr(engine, operation)("B", lobby)
    assert engine.state.start.phase == "terminated"
    assert engine._go_delivered == set()
    assert engine._readiness_deadline is engine._arrival_deadline is None
    assert engine.state.start.deadline is engine.state.start.remaining_s is None
    assert not engine.state.start.deadline_expired and engine.state.start.timeout_missing == []
    assert [r["data"]["start"] for r in start_records(path)].count("timeout") == 1
    assert all(r["data"]["lobby_id"] == lobby for r in start_records(path))


def test_p4_force_at_deadline_records_current_missing_then_one_go(coordinator):
    engine, _, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    mono.now += 120
    forced = engine.continue_start(lobby)
    cause = {"cause": "timeout_continuation", "phase": "readiness", "missing": ["B"]}
    assert forced["go"] and forced["remaining_s"] == 120
    assert forced["explicit_ready"] == {"A": True, "B": False}
    assert forced["implicit_ready"] == {"A": False, "B": False}
    assert forced["degraded"] and forced["degraded_causes"] == [cause]
    facts = start_records(path)
    assert [r["data"]["start"] for r in facts] == ["ready", "timeout", "continue", "go"]
    assert facts[1]["data"] == {
        "start": "timeout", "lobby_id": lobby, "phase": "readiness", "missing": ["B"]}
    assert facts[2]["data"] == {"start": "continue", "lobby_id": lobby, **cause}
    assert facts[2]["side"] is None
    engine.start_status("A", lobby)
    engine.start_status("B", lobby)
    engine._match.observe(A="arrived-A", B="arrived-B")
    complete = engine.snapshot()["start"]
    assert complete["start_eligible"] and complete["go"] == forced["go"]
    assert complete["explicit_ready"] == {"A": True, "B": False}
    assert complete["degraded"] and complete["degraded_causes"] == [cause]
    assert start_records(path) == facts


@pytest.mark.parametrize("case", [
    "early", "repeat_force", "automatic_go", "arrival", "complete",
    "countdown", "running", "replaced", "invalidated", "stopping",
])
def test_p4_refused_continuation_preserves_decisions_and_windows(coordinator, case):
    engine, _, mono, path = coordinator
    lobby = open_coordinator(engine)
    if case == "early":
        mono.now += 119
    elif case == "repeat_force":
        mono.now += 120
        engine.continue_start(lobby)
    elif case in ("automatic_go", "arrival", "complete", "countdown", "running"):
        mono.now += 130 if case == "automatic_go" else 0
        engine.submit_ready("A", lobby)
        engine.submit_ready("B", lobby)
        if case in ("complete", "countdown", "running"):
            engine.start_status("A", lobby)
            engine._match.observe(A="arrived-A", B="arrived-B")
        if case in ("countdown", "running"):
            engine._match.enter_phase(case)
    elif case == "replaced":
        with engine.lock:
            engine._open_start()
        engine._match.observe(A="manual-A")
    elif case == "invalidated":
        engine._match.enter_phase("over")
    else:
        engine._stop.set()
    before = engine.snapshot()["start"]
    deadlines = (engine._readiness_deadline, engine._arrival_deadline)
    records = start_records(path)
    with pytest.raises(ActionRefused):
        engine.continue_start(lobby)
    assert engine.snapshot()["start"] == before
    assert (engine._readiness_deadline, engine._arrival_deadline) == deadlines
    assert start_records(path) == records
    assert engine._client is None and engine._thread is None


@pytest.mark.parametrize("phase", ["readiness", "arrival"])
@pytest.mark.parametrize("pending_bypass", [False, True])
def test_p4_stale_continuation_reconciles_due_timeout_without_approval(
    coordinator, phase, pending_bypass,
):
    engine, _, mono, path = coordinator
    stale_lobby = open_coordinator(engine)
    with engine.lock:
        engine._open_start()
    lobby = engine.state.start.lobby_id
    if phase == "arrival":
        engine.submit_ready("A", lobby)
        engine.submit_ready("B", lobby)
    if pending_bypass:
        engine._match.observe(A="manual-A")
    before = engine.snapshot()["start"]
    deadlines = (engine._readiness_deadline, engine._arrival_deadline)
    records = start_records(path)
    mono.now += 120
    with pytest.raises(ActionRefused):
        engine.continue_start(stale_lobby)
    # Inspect before any fresh snapshot/status can reconcile on the stale call's behalf.
    assert engine.state.start.deadline_expired
    expected_missing = ["B"] if phase == "arrival" and pending_bypass else ["A", "B"]
    new_records = start_records(path)[len(records):]
    assert len(new_records) == 1 and new_records[0]["side"] is None
    assert new_records[0]["data"] == {
        "start": "timeout", "lobby_id": lobby, "phase": phase, "missing": expected_missing,
    }
    after = engine.snapshot()["start"]
    for key in ("go", "pending_decision", "degraded_causes", "explicit_ready", "implicit_ready"):
        assert after[key] == before[key]
    assert (engine._readiness_deadline, engine._arrival_deadline) == deadlines
    records = start_records(path)
    with pytest.raises(ActionRefused):
        engine.continue_start(stale_lobby)
    assert start_records(path) == records


@pytest.mark.parametrize("both_explicit", [False, True])
def test_p4_two_expired_bypasses_need_separate_side_approvals(coordinator, both_explicit):
    engine, _, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine._match.observe(A="manual-A", B="manual-B")
    deadline = engine._readiness_deadline
    mono.now += 120
    if both_explicit:
        engine.submit_ready("A", lobby)
        engine.submit_ready("B", lobby)
    first = engine.continue_start(lobby)
    assert first["go"] is None and first["deadline_expired"]
    assert first["remaining_s"] == 0 and engine._readiness_deadline == deadline
    assert first["pending_decision"] == {"cause": "legacy_bypass", "side": "B"}
    assert first["implicit_ready"] == {"A": True, "B": False}
    second = engine.continue_start(lobby)
    assert second["go"] and second["pending_decision"] is None
    assert second["start_eligible"] and second["phase"] == "complete"
    assert second["explicit_ready"] == {"A": both_explicit, "B": both_explicit}
    assert second["degraded_causes"] == [
        {"cause": "legacy_bypass", "side": side} for side in ("A", "B")]
    facts = start_records(path)
    assert [(r["side"], r["data"]["cause"]) for r in facts
            if r["data"]["start"] == "continue"] == [
        ("A", "bypass_continuation"), ("B", "bypass_continuation")]
    assert sum(r["data"]["start"] == "timeout" for r in facts) == 1
    assert sum(r["data"]["start"] == "go" for r in facts) == 1
    with pytest.raises(ActionRefused):
        engine.continue_start(lobby)
    assert start_records(path) == facts


@pytest.mark.parametrize("elapsed", [10, 130])
@pytest.mark.parametrize("actual_delivery", [False, True])
def test_p4_post_go_connection_accounts_only_undelivered_go_without_local_spawn(
    local_host, local_observation, elapsed, actual_delivery,
):
    engine, mono, calls, _ = local_host
    # AC22 uses the standard 120-second window with a prepared local client.
    engine.go_timing["go_timeout_s"] = 120
    with engine.lock:
        engine._open_start()
    engine._match = local_observation
    try:
        lobby = engine.state.start.lobby_id
        engine._prepare_local(lobby)
        engine.submit_ready("A", lobby)
        go = engine.submit_ready("B", lobby)["go"]  # actual delivery to B
        if actual_delivery:
            assert engine.start_status("A", lobby)["go"] == go
        deadline = engine._arrival_deadline
        utc_deadline = engine.snapshot()["start"]["deadline"]
        mono.now += elapsed
        local_observation.observe(A="manual-A")
        public = engine.snapshot()["start"]
        cause = {"cause": "legacy_bypass", "side": "A"}
        assert public["go"] == go and public["pending_decision"] is None
        assert public["degraded_causes"] == ([] if actual_delivery else [cause])
        assert public["degraded"] is (not actual_delivery)
        assert public["deadline"] == utc_deadline and engine._arrival_deadline == deadline
        assert public["remaining_s"] == max(0, 120 - elapsed)
        assert public["deadline_expired"] is (elapsed >= 120)
        assert not public["start_eligible"]
        assert engine.start_status("B", lobby)["launch_authorized"]
        before = start_records(local_observation._journal.path)
        for _ in range(3):
            local_observation.observe(A="manual-A")
            with pytest.raises(ActionRefused):
                engine.continue_start(lobby)
            assert not engine.action("continue_start")[0]
            # Exercise the actual dispatch path: a connected local side must not spawn.
            assert engine._dispatch_local_client(lobby)[0]
            assert engine.start_status("B", lobby)["go"] == go
        assert start_records(local_observation._journal.path) == before
        assert sum(r["data"]["start"] == "bypass" for r in before) == (0 if actual_delivery else 1)
        assert sum(r["data"]["start"] == "go" for r in before) == 1
        assert not any(r["data"]["start"] == "continue" for r in before)
        assert calls == []
        local_observation.observe(B="arrived-B")
        complete = engine.snapshot()["start"]
        assert complete["start_eligible"] and complete["go"] == go
        assert complete["degraded_causes"] == public["degraded_causes"]
        assert complete["deadline"] is None and calls == []
    finally:
        engine._match = None


@pytest.mark.parametrize("phase", ["readiness", "arrival"])
def test_p4_cancel_expired_waiting_needs_no_approval(coordinator, phase, monkeypatch):
    engine, _, mono, path = coordinator
    lobby = open_coordinator(engine)
    if phase == "readiness":
        engine._match.observe(A="manual-A")
    else:
        engine.submit_ready("A", lobby)
        engine.submit_ready("B", lobby)
    mono.now += 120
    waiting = engine.snapshot()["start"]
    assert waiting["deadline_expired"]
    assert bool(waiting["pending_decision"]) is (phase == "readiness")
    # This journal/presence double has no server pair to shut down.
    monkeypatch.setattr(engine._match, "shutdown", lambda: True)
    assert engine.action("cancel")[0]
    assert engine.state.start.phase == "terminated" and engine.state.start.lobby_id is None
    assert engine._readiness_deadline is engine._arrival_deadline is None
    with pytest.raises(ActionRefused):
        engine.continue_start(lobby)
    assert not any(r["data"]["start"] == "continue" for r in start_records(path))


@pytest.mark.parametrize("decision", ["force", "bypass"])
def test_p4_concurrent_continuations_and_reads_record_one_decision(coordinator, decision):
    engine, _, mono, path = coordinator
    lobby = open_coordinator(engine)
    if decision == "bypass":
        engine._match.observe(A="manual-A")
        engine.submit_ready("B", lobby)
    else:
        engine.submit_ready("A", lobby)
    mono.now += 120
    barrier = Barrier(12)

    def call(index):
        barrier.wait()
        if index % 2:
            return engine.start_status("B", lobby)
        try:
            engine.continue_start(lobby)
            return True
        except ActionRefused:
            return False

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(call, range(12)))
    assert sum(result is True for result in results) == 1
    assert sum(result is False for result in results) == 5
    public = engine.snapshot()["start"]
    assert public["go"] and public["pending_decision"] is None
    assert public["explicit_ready"] == {"A": decision == "force", "B": decision == "bypass"}
    facts = start_records(path)
    assert [r["data"]["start"] for r in facts] == (
        ["bypass", "ready"] if decision == "bypass" else ["ready"]
    ) + ["timeout", "continue", "go"]
    approval = facts[-2]
    assert approval["side"] == ("A" if decision == "bypass" else None)
    cause = {"cause": "legacy_bypass", "side": "A"} if decision == "bypass" else {
        "cause": "timeout_continuation", "phase": "readiness", "missing": ["B"]}
    assert public["degraded_causes"] == [cause]
    assert approval["data"] == {"start": "continue", "lobby_id": lobby, **(
        {"cause": "bypass_continuation"} if decision == "bypass" else cause)}
    assert engine._client is None and engine._thread is None


@pytest.fixture
def native_local(local_host, local_observation, monkeypatch):
    """Use native dispatch/authorization, doubling only OS creation and observation."""
    from service import engine as module

    engine, mono, calls, process = local_host
    engine.go_timing["go_timeout_s"] = 120
    engine._match = local_observation
    monkeypatch.setattr(local_observation, "shutdown", lambda: True)
    with engine.lock:
        engine._open_start()
    engine._managed_client_dispatch = True
    engine._client_launcher = module.launch_client
    monkeypatch.setattr(module, "_spawn_detached", lambda *args: calls.append(args) or process)

    def running(timeout):
        raise module.subprocess.TimeoutExpired("client", timeout)

    process.wait = running
    yield engine, mono, calls, process
    engine._match = None


def hold_local_work(engine, monkeypatch, barrier):
    entered, resume = Event(), Event()
    if barrier == "native":
        launch = engine._client_launcher

        def delayed(*args, dispatch, **kwargs):
            def authorize(spawn):
                entered.set()
                assert resume.wait(5)
                return dispatch(spawn)
            return launch(*args, dispatch=authorize, **kwargs)

        monkeypatch.setattr(engine, "_client_launcher", delayed)
    else:
        name = {"preparation": "_prepare_local_client", "process": "_client_alive",
                "dispatch": "_dispatch_local_client"}[barrier]
        original = getattr(engine, name)

        def delayed(*args, **kwargs):
            # In particular, retain a process observation made BEFORE the delay.
            if barrier == "process":
                result = original(*args, **kwargs)
            entered.set()
            assert resume.wait(5)
            return result if barrier == "process" else original(*args, **kwargs)

        monkeypatch.setattr(engine, name, delayed)
    return entered, resume


@pytest.mark.parametrize("mode", ["host", "referee"])
@pytest.mark.parametrize("barrier", ["preparation", "process", "dispatch", "native"])
@pytest.mark.parametrize("outcome", ["expiry", "cancel", "rematch", "shutdown", "connected", "complete"])
def test_p5_local_barriers_preserve_only_current_authority(
    native_local, local_observation, monkeypatch, mode, barrier, outcome,
):
    engine, mono, calls, _ = native_local
    lobby = engine.state.start.lobby_id
    # Let work enter each real barrier, including final native authorization. Referee
    # selection while work waits must revoke the local path as well as future actions.
    engine.submit_ready("B", lobby)
    entered, resume = hold_local_work(engine, monkeypatch, barrier)
    with ThreadPoolExecutor(8) as pool:
        answer = pool.submit(engine.action, "ready")
        try:
            assert entered.wait(5)
            assert calls == []
            if mode == "referee":
                engine._change_state(lambda current: current.config.update(mode=mode))
                assert not engine.action("ready")[0]
            mono.now += 120
            expired = engine.snapshot()["start"]
            assert expired["deadline_expired"] and not expired["timeout_latched"]
            assert not expired["degraded"] and expired["pending_decision"] is None
            if outcome == "cancel":
                assert engine.action("cancel")[0]
                engine.action("cancel")
            elif outcome == "rematch":
                local_observation.enter_phase("over")
                new = restart_coordinator(engine, monkeypatch, rematch=True)
                assert new != lobby
            elif outcome == "shutdown":
                assert engine.shutdown()
            elif outcome in ("connected", "complete"):
                local_observation.observe(A="manual-A", **({"B": "manual-B"} if outcome == "complete" else {}))
                if outcome == "complete":
                    local_observation.observe(A=None)
            # Reads and concurrent protected actions remain safe while the work waits.
            fresh = engine.snapshot()["start"]
            assert calls == []
            concurrent = [pool.submit(engine.action, "ready") for _ in range(6)] if outcome == "expiry" else [
                pool.submit(engine.snapshot) for _ in range(6)]
        finally:
            resume.set()
        answer.result(5)
        for future in concurrent:
            future.result(5)
    expected = int(mode == "host" and outcome == "expiry")
    assert len(calls) == expected
    if outcome == "expiry":
        go = engine.state.start.go
        for _ in range(12):
            engine.action("ready")
            engine.action("open_game")
            engine.action("continue_start")
            engine.start_status("B", lobby)
        assert engine.state.start.go == go and len(calls) == expected
        facts = start_records(local_observation._journal.path)
        assert sum(r["data"]["start"] == "go" for r in facts) == 1
        assert not any(r["data"]["start"] == "continue" for r in facts)
    elif outcome in ("cancel", "rematch", "shutdown"):
        assert not answer.result()[0]
        assert engine.snapshot()["start"] == fresh
        assert engine._local_prepared is engine._local_preparing is None
        assert engine._local_dispatching is engine._local_launch_go is engine._local_waiter is None
        assert engine._client is None
        invalidated = [r for r in local_observation._journal.path.read_text().splitlines()
                       if '"start_invalidated"' in r and lobby in r]
        assert len(invalidated) == 1


@pytest.mark.parametrize("mode", ["host", "referee"])
@pytest.mark.parametrize("barrier", ["preparation", "process", "dispatch", "native"])
def test_p5_referee_never_enters_local_launch_work(native_local, monkeypatch, mode, barrier):
    engine, mono, calls, _ = native_local
    engine._change_state(lambda current: current.config.update(mode=mode))
    entered, resume = hold_local_work(engine, monkeypatch, barrier)
    if mode == "host":
        # The host case actually crosses this barrier; referee refusal precedes it.
        engine.submit_ready("B", engine.state.start.lobby_id)
    with ThreadPoolExecutor(8) as pool:
        answer = pool.submit(engine.action, "ready")
        try:
            if mode == "host":
                assert entered.wait(5)
            else:
                assert not answer.result(5)[0]
                assert not entered.is_set()
                for side in ("A", "B"):
                    engine.submit_ready(side, engine.state.start.lobby_id)
            mono.now += 120
            assert engine.snapshot()["start"]["deadline_expired"]
            assert calls == []
            polls = [pool.submit(engine.start_status, "B", engine.state.start.lobby_id) for _ in range(12)]
        finally:
            resume.set()
        answer.result(5)
        for future in polls:
            future.result(5)
        list(pool.map(lambda _: engine.action("ready"), range(12)))
    assert len(calls) == int(mode == "host")
    if mode == "referee":
        assert not entered.is_set()
        assert engine._local_prepared is engine._local_dispatching is engine._local_launch_go is None


@pytest.mark.parametrize("elapsed", [0, 120])
@pytest.mark.parametrize("decision", ["normal", "bypass"])
def test_p5_local_wait_guidance_mentions_only_actionable_decisions(local_host, local_observation, elapsed, decision):
    engine, mono, calls, _ = local_host
    if decision == "bypass":
        local_observation.observe(B="manual-B")
    mono.now += elapsed
    ok, message = engine.action("ready")
    assert ok and calls == []
    actionable = decision == "bypass" or elapsed >= 120
    assert ("décision de l'hôte" in message) is actionable


@pytest.mark.parametrize("termination", ["cancel", "rematch", "shutdown", "expiry"])
@pytest.mark.parametrize("barrier", ["observation", "journal"])
def test_p5_spawn_handle_survives_slow_observation_without_stale_result(
    native_local, local_observation, monkeypatch, termination, barrier,
):
    from service import engine as module

    engine, mono, calls, process = native_local
    old = engine.state.start.lobby_id
    engine.submit_ready("B", old)
    entered, resume = Event(), Event()

    if barrier == "observation":
        def observe(timeout):
            entered.set()
            assert resume.wait(5)
            raise module.subprocess.TimeoutExpired("client", timeout)

        process.wait = observe
    else:
        launch, record = engine._client_launcher, local_observation._record_state

        def late_launch(*args, **kwargs):
            mono.now += 120  # Final native authority check queues arrival expiry.
            return launch(*args, **kwargs)

        def delayed_record(data, side=None):
            if data.get("start") == "timeout":
                entered.set()
                assert resume.wait(5)
            return record(data, side)

        monkeypatch.setattr(engine, "_client_launcher", late_launch)
        monkeypatch.setattr(local_observation, "_record_state", delayed_record)
    with ThreadPoolExecutor(1) as pool:
        answer = pool.submit(engine.action, "ready")
        try:
            assert entered.wait(5) and len(calls) == 1
            # Retain the process during both observation and final journal I/O.
            assert engine._client is process
            if termination == "cancel":
                assert engine.action("cancel")[0]
            elif termination == "shutdown":
                assert engine.shutdown()
            elif termination == "rematch":
                local_observation.enter_phase("over")
                new = restart_coordinator(engine, monkeypatch, rematch=True)
                if barrier == "observation":
                    engine.submit_ready("B", new)
                    assert engine.action("ready")[0]
                    assert engine._local_launch_go == engine.state.start.go
            else:
                mono.now += 120
                assert engine.snapshot()["start"]["deadline_expired"]
            fresh = engine.snapshot()["start"]
        finally:
            resume.set()
        assert answer.result(5)[0] is (termination == "expiry")
    assert engine._client is process and len(calls) == 1
    assert engine.snapshot()["start"] == fresh
    if termination == "rematch" and barrier == "journal":
        engine.submit_ready("B", new)
        assert engine.action("ready")[0]
        assert engine._local_launch_go == engine.state.start.go
        assert len(calls) == 1


@pytest.mark.parametrize("mode", ["host", "referee"])
@pytest.mark.parametrize("barrier,phase", [
    ("preparation", "arrival"), ("process", "readiness"), ("dispatch", "readiness"),
])
def test_p5_local_work_can_cross_either_independent_window(
    native_local, monkeypatch, mode, barrier, phase,
):
    engine, mono, calls, _ = native_local
    lobby = engine.state.start.lobby_id
    if phase == "arrival":
        engine.submit_ready("A", lobby)
        engine.submit_ready("B", lobby)
    entered, resume = hold_local_work(engine, monkeypatch, barrier)
    with ThreadPoolExecutor(1) as pool:
        answer = pool.submit(engine.action, "ready")
        try:
            assert entered.wait(5)
            if mode == "referee":
                engine._change_state(lambda current: current.config.update(mode=mode))
            before = engine.snapshot()["start"]
            assert before["phase"] == phase
            mono.now += 120
            expired = engine.snapshot()["start"]
            assert expired["deadline_expired"]
            assert expired["deadline"] == before["deadline"]
            assert calls == []
            if phase == "readiness":
                assert expired["go"] is None
                engine.submit_ready("B", lobby)
                fresh = engine.snapshot()["start"]
                assert fresh["go"] and fresh["remaining_s"] == 120
        finally:
            resume.set()
        answer.result(5)
    assert len(calls) == int(mode == "host")
    facts = start_records(engine._match._journal.path)
    assert sum(r["data"]["start"] == "go" for r in facts) == 1
    assert [r["data"] for r in facts if r["data"]["start"] == "timeout"] == [{
        "start": "timeout", "lobby_id": lobby, "phase": phase,
        "missing": ["B"] if phase == "readiness" else ["A", "B"],
    }]
    assert not engine.state.start.degraded


@pytest.mark.parametrize("mode", ["host", "referee"])
@pytest.mark.parametrize("retry", ["ready", "open_game", "waiter"])
def test_p5_native_oserror_retry_and_polling_keep_same_expired_go(
    native_local, monkeypatch, mode, retry,
):
    from service import engine as module

    engine, mono, calls, process = native_local
    engine._change_state(lambda current: current.config.update(mode=mode))
    lobby = engine.state.start.lobby_id
    engine.submit_ready("B", lobby)

    def spawn(*args):
        calls.append(args)
        if len(calls) == 1:
            raise OSError(11, "temporarily unavailable")
        return process

    monkeypatch.setattr(module, "_spawn_detached", spawn)
    assert not engine.action("ready")[0]
    if mode == "referee":
        engine.submit_ready("A", lobby)
    assert engine._client is engine._local_launch_go is engine._local_dispatching is None
    go = engine.state.start.go
    deadline = engine.snapshot()["start"]["deadline"]
    mono.now += 120
    with ThreadPoolExecutor(12) as pool:
        replies = list(pool.map(lambda _: engine.start_status("B", lobby), range(12)))
    assert all(r["go"] == go and r["launch_authorized"] and r["deadline_expired"] for r in replies)
    assert len(calls) == int(mode == "host")
    assert not engine.action("continue_start")[0]
    if retry == "waiter":
        # Deterministic direct execution of the production waiter with its real status
        # and dispatch calls. A referee's stale waiter must refuse before spawning.
        monkeypatch.setattr(engine._stop, "wait", lambda _: False)
        engine._wait_local_start(lobby)
    else:
        with ThreadPoolExecutor(12) as pool:
            list(pool.map(lambda _: engine.action(retry), range(12)))
    assert len(calls) == (2 if mode == "host" else 0)
    assert engine._client is (process if mode == "host" else None)
    assert engine.state.start.go == go
    assert engine.snapshot()["start"]["deadline"] == deadline
    assert engine._local_dispatching is engine._local_waiter is None
    facts = start_records(engine._match._journal.path)
    assert [r["data"]["start"] for r in facts].count("go") == 1
    assert [r["data"]["start"] for r in facts].count("timeout") == 1
    assert not any(r["data"]["start"] == "continue" for r in facts)


@pytest.mark.parametrize("change", ["cancel", "rematch", "shutdown", "go", "referee"])
def test_p5_injected_launcher_retains_process_after_authority_changes(local_host, monkeypatch, change):
    engine, _, calls, process = local_host
    lobby = engine.state.start.lobby_id
    engine.submit_ready("B", lobby)
    entered, resume = Event(), Event()
    launch = engine._client_launcher

    def delayed_launch(*args, **kwargs):
        client = launch(*args, **kwargs)
        entered.set()
        assert resume.wait(5)
        return client

    monkeypatch.setattr(engine, "_client_launcher", delayed_launch)
    with ThreadPoolExecutor(1) as pool:
        answer = pool.submit(engine.action, "ready")
        try:
            assert entered.wait(5) and len(calls) == 1
            if change == "cancel":
                assert engine.action("cancel")[0]
            elif change == "shutdown":
                assert engine.shutdown()
            elif change == "rematch":
                engine._change_state(lambda current: setattr(current, "phase", "over"))
                new = restart_coordinator(engine, monkeypatch, rematch=True)
                engine.submit_ready("B", new)
            elif change == "go":
                engine._change_state(lambda current: setattr(current.start, "go", "f" * 32))
            else:
                engine._change_state(lambda current: current.config.update(mode="referee"))
            fresh = engine.snapshot()["start"]
        finally:
            resume.set()
        ok, message = answer.result(5)
    assert engine._client is process and engine._client_alive()
    assert engine.snapshot()["start"] == fresh
    assert ok is (change in ("go", "referee"))
    if ok:
        assert "client PZ déjà lancé" in message
    if change == "rematch":
        assert engine.action("ready")[0]
    assert len(calls) == 1


@pytest.mark.parametrize("change", ["go", "referee"])
def test_p5_managed_spawn_reports_existing_client_after_authority_changes(native_local, change):
    from service import engine as module

    engine, _, calls, process = native_local
    lobby = engine.state.start.lobby_id
    engine.submit_ready("B", lobby)

    def observe(timeout):
        assert engine._client is process
        if change == "go":
            engine._change_state(lambda current: setattr(current.start, "go", "f" * 32))
        else:
            engine._change_state(lambda current: current.config.update(mode="referee"))
        raise module.subprocess.TimeoutExpired("client", timeout)

    process.wait = observe
    ok, message = engine.action("ready")
    assert ok and "client PZ déjà lancé" in message
    assert engine._client is process and len(calls) == 1
    assert engine._local_launch_go is not None
    assert "A" in engine._go_delivered
    engine.action("ready")
    assert len(calls) == 1


@pytest.mark.parametrize("entry", ["ready", "open_game", "continue_start", "waiter"])
@pytest.mark.parametrize("stage", ["before_spawn", "after_spawn"])
def test_p5_local_journal_oserror_is_not_a_launch_failure(
    native_local, local_observation, monkeypatch, entry, stage,
):
    engine, mono, calls, process = native_local
    lobby = engine.state.start.lobby_id
    engine.submit_ready("B", lobby)
    if entry == "continue_start":
        mono.now += 120  # A real missing-readiness force, before the arrival window.
    elif entry == "waiter":
        engine._prepare_local(lobby)
        engine.submit_ready("A", lobby)
        monkeypatch.setattr(engine._stop, "wait", lambda _: False)

    record = local_observation._record_state

    def fail_arrival_timeout(data, side=None):
        if data.get("start") == "timeout" and data.get("phase") == "arrival":
            raise OSError("arrival journal unavailable")
        return record(data, side)

    monkeypatch.setattr(local_observation, "_record_state", fail_arrival_timeout)
    name = "_client_alive" if stage == "before_spawn" else "_client_launcher"
    original = getattr(engine, name)

    def cross_deadline(*args, **kwargs):
        mono.now += 120
        return original(*args, **kwargs)

    monkeypatch.setattr(engine, name, cross_deadline)
    with pytest.raises(OSError, match="arrival journal unavailable"):
        if entry == "waiter":
            engine._wait_local_start(lobby)
        else:
            engine.action(entry)
    assert engine._local_dispatching is engine._local_waiter is None
    logs = [row["msg"] for row in engine.snapshot()["logs"]]
    assert not any("lancez PZ à la main" in message for message in logs)
    assert len(calls) == int(stage == "after_spawn")
    if stage == "after_spawn":
        assert engine._client is process
        assert engine._local_launch_go == engine.state.start.go
        assert any("client PZ lancé sans Steam" in message for message in logs)
    else:
        assert engine._client is engine._local_launch_go is None
    monkeypatch.setattr(engine, name, original)
    monkeypatch.setattr(local_observation, "_record_state", record)
    go = engine.state.start.go
    assert engine.action("ready")[0] is (stage == "before_spawn")
    assert len(calls) == 1 and engine.state.start.go == go


def test_p5_native_spawn_and_final_check_share_cancellation_lock(native_local, monkeypatch):
    from service import engine as module

    engine, _, calls, process = native_local
    lobby = engine.state.start.lobby_id
    engine.submit_ready("B", lobby)
    checked, cancel_requested, observed, resume = Event(), Event(), Event(), Event()
    require_go = engine._require_local_go

    def checked_authority(*args):
        require_go(*args)
        if engine._local_dispatching is not None:
            checked.set()

    def spawn(*args):
        assert checked.is_set()
        # Both the final check and OS creation must be in the same critical section.
        assert engine.lock._is_owned()
        assert cancel_requested.wait(5)
        assert engine.state.start.lobby_id == lobby
        calls.append(args)
        return process

    def observe(timeout):
        observed.set()
        assert resume.wait(5)
        raise module.subprocess.TimeoutExpired("client", timeout)

    def cancel():
        cancel_requested.set()
        return engine.action("cancel")

    monkeypatch.setattr(engine, "_require_local_go", checked_authority)
    monkeypatch.setattr(module, "_spawn_detached", spawn)
    process.wait = observe
    with ThreadPoolExecutor(2) as pool:
        answer = pool.submit(engine.action, "ready")
        try:
            assert checked.wait(5)
            cancelled = pool.submit(cancel)
            assert cancelled.result(5)[0]
            assert observed.wait(5)
            assert engine.snapshot()["start"]["phase"] == "terminated"
        finally:
            resume.set()
        assert not answer.result(5)[0]
    assert len(calls) == 1 and engine._client is process
    assert engine._local_dispatching is engine._local_launch_go is None


@pytest.mark.parametrize("barrier", ["preparation", "process", "dispatch", "native"])
def test_p5_dispatch_discovered_expiry_is_durable_without_polling(native_local, monkeypatch, barrier):
    engine, mono, calls, _ = native_local
    lobby = engine.state.start.lobby_id
    engine.submit_ready("B", lobby)
    entered, resume = hold_local_work(engine, monkeypatch, barrier)
    with ThreadPoolExecutor(1) as pool:
        answer = pool.submit(engine.action, "ready")
        try:
            assert entered.wait(5)
            mono.now += 120
            # No snapshot or status call: the local path must discover and write expiry.
        finally:
            resume.set()
        assert answer.result(5)[0]
    assert len(calls) == 1
    facts = start_records(engine._match._journal.path)
    assert [r["data"] for r in facts if r["data"]["start"] == "timeout"] == [{
        "start": "timeout", "lobby_id": lobby,
        "phase": "readiness" if barrier == "preparation" else "arrival",
        "missing": ["A"] if barrier == "preparation" else ["A", "B"],
    }]


@pytest.mark.parametrize("outcome", ["expiry", "cancel", "rematch", "shutdown", "journal_error"])
def test_p5_local_dispatch_rechecks_after_expiry_journal_io(
    native_local, local_observation, monkeypatch, outcome,
):
    engine, mono, calls, _ = native_local
    lobby = engine.state.start.lobby_id
    engine.submit_ready("B", lobby)
    inspected, inspect_resume = hold_local_work(engine, monkeypatch, "process")
    writing, write_resume = Event(), Event()
    record = local_observation._record_state

    def delayed_record(data, side=None):
        if data.get("start") == "timeout":
            writing.set()
            assert write_resume.wait(5)
            if outcome == "journal_error":
                raise RuntimeError("timeout journal unavailable")
        return record(data, side)

    monkeypatch.setattr(local_observation, "_record_state", delayed_record)
    with ThreadPoolExecutor(1) as pool:
        answer = pool.submit(engine.action, "ready")
        try:
            assert inspected.wait(5)
            go = engine.state.start.go
            mono.now += 120
            inspect_resume.set()
            assert writing.wait(5)
            waiting = engine.snapshot()["start"]
            assert waiting["deadline_expired"] and waiting["go"] == go
            assert calls == []
            if outcome == "cancel":
                assert engine.action("cancel")[0]
            elif outcome == "rematch":
                local_observation.enter_phase("over")
                assert restart_coordinator(engine, monkeypatch, rematch=True) != lobby
            elif outcome == "shutdown":
                assert engine.shutdown()
            elif outcome == "expiry":
                mono.now += 120
            fresh = engine.snapshot()["start"]
        finally:
            inspect_resume.set()
            write_resume.set()
        if outcome == "journal_error":
            with pytest.raises(RuntimeError, match="timeout journal unavailable"):
                answer.result(5)
        else:
            assert answer.result(5)[0] is (outcome == "expiry")
    assert len(calls) == int(outcome == "expiry")
    assert engine._local_dispatching is None
    assert engine.snapshot()["start"] == fresh
    facts = start_records(local_observation._journal.path)
    assert sum(r["data"]["start"] == "timeout" for r in facts) == int(outcome != "journal_error")
    assert sum(r["data"]["start"] == "go" for r in facts) == 1
    assert not any(r["data"]["start"] == "continue" for r in facts)


# P6 exercises RealMatch itself; only the game processes and clocks are doubles.


@pytest.mark.parametrize("helper", [Lobby, Duel])
@pytest.mark.parametrize("manual_sides", [("A",), SIDES])
def test_p6_real_helpers_approve_each_bypass_after_readiness_expiration(
    engine_rig, monkeypatch, helper, manual_sides,
):
    lobby = helper(engine_rig, "demo")
    p12_resolve_arrivals(lobby, manual_sides)
    lobby.at(130)
    for side in manual_sides:
        lobby.mods[side].beat(players=(PLAYERS[side],))
    lobby.sync_pump()
    assert lobby.state()["start"]["deadline_expired"]
    engine = lobby.engine
    approvals = []
    approve = engine.continue_start

    def record_approval(identity):
        approvals.append(lobby.state()["start"]["pending_decision"].copy())
        return approve(identity)

    monkeypatch.setattr(engine, "continue_start", record_approval)
    lobby.authorize_start()
    assert approvals == [{"cause": "legacy_bypass", "side": side} for side in manual_sides]
    if len(manual_sides) == 1:
        p12_resolve_arrivals(lobby, ("B",))
    assert engine_rig.wait("countdown", "error")["phase"] == "countdown"
    facts = [r["data"] for r in lobby.records("state") if "start" in r["data"]]
    assert sum(r["start"] == "go" for r in facts) == 1
    assert [r["cause"] for r in facts if r["start"] == "continue"] == [
        "bypass_continuation" for side in manual_sides]
    assert lobby.state()["start"]["degraded_causes"] == [
        {"cause": "legacy_bypass", "side": side} for side in manual_sides]
    assert engine._client is None


@pytest.mark.parametrize("present,checks", [
    ((), "resolved"),
    (("A",), "resolved"),
    (("A",), "unresolved"),
    (SIDES, "resolved"),
    (SIDES, "unresolved"),
    (SIDES, "contract"),
])
def test_p6_real_late_arrival_requires_presence_contract_and_probes(
    engine_rig, present, checks,
):
    duel = Duel(engine_rig)
    duel.authorize_start()
    engine = duel.engine
    identity = duel.state()["start"]["lobby_id"]
    go = duel.state()["start"]["go"]
    if "A" in present:
        duel.at(110)
        seq = duel.join("A")
        if checks != "unresolved":
            duel.mods["A"].cmd_result(seq, "applied", spawned=1)
        duel.sync_pump()
    duel.at(130)
    expired = duel.state()["start"]
    assert expired["deadline_expired"] and expired["go"] == go
    assert expired["timeout_missing"] == (["B"] if present else list(SIDES))
    assert engine.start_status("B", identity)["go"] == go
    if checks == "contract":
        # Break an actual sealed prerequisite, without replacing coordinator logic.
        write_ini(engine.zomboid_dir / "Server" / "duelB.ini", {"Mods": "wrong"})
    if "B" in present:
        seq = duel.join("B")
        if checks != "unresolved":
            duel.mods["B"].cmd_result(seq, "applied", spawned=1)
    duel.sync_pump()
    if present == SIDES and checks == "resolved":
        assert engine_rig.wait("countdown", "error")["phase"] == "countdown"
        assert engine._match._countdown_end_ms == (L_S + 130 + engine.runtime["countdown_s"]) * MS
    elif present == SIDES and checks == "contract":
        assert engine_rig.wait("error")["phase"] == "error"
        assert "countdown" not in duel.phases()
    else:
        assert duel.state()["phase"] == "lobby"
        assert "countdown" not in duel.phases()
    facts = [r["data"] for r in duel.records("state") if "start" in r["data"]]
    assert sum(r["start"] == "go" for r in facts) == 1
    assert [r for r in facts if r["start"] == "continue"] == []
    assert engine._client is None


@pytest.mark.parametrize("side", SIDES)
def test_p6_running_waits_for_current_start_connection_view(engine_rig, monkeypatch, side):
    duel = Duel(engine_rig)
    duel.join_and_resolve()
    assert engine_rig.wait("countdown", "error")["phase"] == "countdown"
    engine, match = duel.engine, duel.engine._match

    # Keep the coordinator view behind the admitted player presence at the boundary.
    with monkeypatch.context() as lag:
        lag.setattr(engine, "_project_start", LaggingStartProjection(engine, side))
        duel.at(engine_rig.runtime["countdown_s"])
        state = duel.state()
        assert state["players"] == match.players == PLAYERS
        assert not state["start"]["connected"][side]
        assert state["phase"] == "countdown"
        assert match._core is None
        reason = "départ en attente : présence des deux joueurs requise"
        assert duel.step("lobby")["detail"] == reason
        duel.sync_pump()
        assert [entry["msg"] for entry in duel.state()["logs"]].count(reason) == 1

    assert engine_rig.wait("running", "error")["phase"] == "running"
    assert duel.phases().count("countdown") == 1
    assert duel.phases().count("running") == 1


def test_p6_replaced_lobby_is_untouched_by_delayed_countdown_wait(
    engine_rig, monkeypatch,
):
    duel = Duel(engine_rig)
    duel.authorize_start()
    engine, match = duel.engine, duel.engine._match
    entered, resume = Event(), Event()
    verify_rules = match._rules_refusal

    def delayed_rules():
        entered.set()
        assert resume.wait(WAIT_S)
        return verify_rules()

    monkeypatch.setattr(match, "_rules_refusal", delayed_rules)
    try:
        for side in SIDES:
            duel.mods[side].cmd_result(duel.join(side), "applied", spawned=1)
        assert entered.wait(WAIT_S)
        with engine.lock:
            engine._open_start()
            replacement = engine.state.start.lobby_id
            engine.state.set_step("lobby", "running", "replacement lobby")
        resume.set()
        duel.sync_pump()
        assert duel.state()["start"]["lobby_id"] == replacement
        assert duel.step("lobby")["detail"] == "replacement lobby"
        assert duel.state()["phase"] == "lobby"
        assert "countdown" not in duel.phases()
    finally:
        resume.set()


@pytest.mark.parametrize("elapsed", [10, 130])
@pytest.mark.parametrize("delivered_a", [False, True])
@pytest.mark.parametrize("mode", ["host", "referee"])
def test_p6_real_post_go_manual_presence_preserves_other_invitation_authority(
    engine_rig, monkeypatch, elapsed, delivered_a, mode,
):
    action = Engine.action

    def choose_mode(self, name, payload=None):
        if name == "start":
            payload = {**(payload or {}), "mode": mode}
        return action(self, name, payload)

    monkeypatch.setattr(Engine, "action", choose_mode)
    duel = Duel(engine_rig)
    engine = duel.engine
    lobby = duel.state()["start"]["lobby_id"]
    # The first response cannot deliver go; only B receives it initially.
    engine.submit_ready("A", lobby)
    go = engine.submit_ready("B", lobby)["go"]
    if delivered_a:
        assert engine.start_status("A", lobby)["go"] == go
    assert engine._go_delivered == (set(SIDES) if delivered_a else {"B"})
    deadline = duel.state()["start"]["deadline"]
    launches = []
    engine._client_launcher = lambda *a, **k: launches.append((a, k))
    duel.at(elapsed)
    p12_resolve_arrivals(duel, ("A",))
    for _ in range(3):
        duel.mods["A"].beat(players=(PLAYERS["A"],))
        duel.sync_pump()
        assert engine._dispatch_local_client(lobby)[0]
    start = duel.state()["start"]
    causes = [] if delivered_a else [{"cause": "legacy_bypass", "side": "A"}]
    assert start["degraded_causes"] == causes
    assert start["pending_decision"] is None and start["go"] == go
    assert start["deadline"] == deadline == L_S + 120
    assert start["remaining_s"] == max(0, 120 - elapsed)
    assert start["deadline_expired"] is (elapsed >= 120)
    context = json.loads(base64.b64decode(next(
        line.split(b" ", 1)[1] for line in engine.side_launcher("B").splitlines()
        if line.startswith(b"::PZDUEL-WAIT ")
    ), validate=True))
    status = engine.start_status("B", lobby, invitation_token=context["token"])
    assert status["launch_authorized"] and status["go"] == go
    with pytest.raises(ActionRefused):
        engine.continue_start(lobby)
    p12_resolve_arrivals(duel, ("B",))
    assert engine_rig.wait("countdown", "error")["phase"] == "countdown"
    facts = [r for r in duel.records("state") if "start" in r["data"]]
    expected = ["ready", "ready", "go"]
    if elapsed >= 120:
        expected.append("timeout")
    if not delivered_a:
        expected.append("bypass")
    assert [r["data"]["start"] for r in facts] == expected
    assert [r["side"] for r in facts if r["data"]["start"] == "bypass"] == (
        [] if delivered_a else ["A"])
    assert launches == [] and engine._client is None


# P12: real callers retain lifecycle identity and their durable evidence across I/O.
@pytest.mark.parametrize("next_call", ["shutdown", "change_state"])
def test_p12_nonwaiting_receipts_do_not_escape_to_later_calls(
    coordinator, monkeypatch, next_call,
):
    engine, _, _, path = coordinator
    lobby = open_coordinator(engine)
    writing, resume = Event(), Event()
    record = engine._match._record_state
    cleanup = []

    def delayed(data, side=None):
        if data.get("start") == "writer":
            writing.set()
            assert resume.wait(5)
        if data.get("start") == "deferred":
            raise OSError("earlier call journal unavailable")
        record(data, side)

    monkeypatch.setattr(engine._match, "_record_state", delayed)
    monkeypatch.setattr(engine, "_close_share", lambda: cleanup.append("share"))
    monkeypatch.setattr(engine._match, "shutdown", lambda: cleanup.append("match") or True)
    with engine.lock:
        engine._queue_start_record("writer")
    with ThreadPoolExecutor(1) as pool:
        writer = pool.submit(engine._flush_start_records)
        try:
            assert writing.wait(5)
            with engine.lock:
                engine._queue_start_record("deferred")
            assert engine.snapshot()["start"]["lobby_id"] == lobby
        finally:
            resume.set()
        with pytest.raises(OSError, match="earlier call journal unavailable"):
            writer.result(5)
    if next_call == "shutdown":
        assert engine.shutdown()
        assert cleanup == ["share", "match"]
    else:
        engine._match.enter_phase("over")
        assert cleanup == ["share"]
    records = [json.loads(line) for line in path.read_text().splitlines()]
    invalidations = [r["data"] for r in records if r["data"].get("start_invalidated")]
    assert invalidations == [{
        "start_invalidated": True, "lobby_id": lobby,
        "cause": "shutdown" if next_call == "shutdown" else "over",
    }]
    assert not engine._pending_start_records
    assert engine._start_record_receipts.pending == []


def test_p12_failed_receipts_are_consumed_after_draining_current_records(coordinator, monkeypatch):
    engine, _, _, path = coordinator
    open_coordinator(engine)
    record = engine._match._record_state

    def failed(data, side=None):
        if data.get("start") in ("failed_first", "failed_second"):
            raise OSError(data["start"])
        record(data, side)

    monkeypatch.setattr(engine._match, "_record_state", failed)
    with engine.lock:
        engine._queue_start_record("failed_first")
        engine._queue_start_record("failed_second")
    # Another writer fails both receipts before their producer reaches its flush.
    with ThreadPoolExecutor(1) as pool:
        for transition in ("failed_first", "failed_second"):
            with pytest.raises(OSError, match=transition):
                pool.submit(engine._flush_start_records).result(5)
    with engine.lock:
        engine._queue_start_record("current")
    with pytest.raises(OSError, match="failed_first"):
        engine._flush_start_records(wait=True)
    assert [r["data"]["start"] for r in start_records(path)] == ["current"]
    assert not engine._pending_start_records
    assert engine._start_record_receipts.pending == []
    # Neither completed error is delivered again to the next call.
    with engine.lock:
        engine._queue_start_record("next")
    engine._flush_start_records(wait=True)
    assert [r["data"]["start"] for r in start_records(path)] == ["current", "next"]


@pytest.mark.parametrize("operation", ["status", "continue"])
@pytest.mark.parametrize("journal_error", [False, True])
def test_p12_response_waits_for_timeout_queued_by_concurrent_snapshot(
    coordinator, monkeypatch, operation, journal_error,
):
    engine, _, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    if operation == "status":
        engine.submit_ready("B", lobby)
    else:
        mono.now += 120
        engine.snapshot()
    flushed, response_resume, writing, write_resume, observed = (Event() for _ in range(5))
    flush = engine._flush_start_records
    record = engine._match._record_state
    condition_wait = engine._start_written.wait
    producer = None

    def delayed_flush(*, wait=False):
        result = flush(wait=wait)
        if get_ident() == producer and not flushed.is_set():
            flushed.set()
            assert response_resume.wait(5)
        return result

    def delayed_record(data, side=None):
        if data.get("start") == "writer":
            writing.set()
            assert write_resume.wait(5)
        if journal_error and data.get("start") == "timeout" and data.get("phase") == "arrival":
            raise OSError("concurrent timeout journal unavailable")
        record(data, side)

    def observed_wait(timeout=None):
        observed.set()
        return condition_wait(timeout)

    def respond():
        nonlocal producer
        producer = get_ident()
        try:
            return (engine.continue_start(lobby) if operation == "continue"
                    else engine.start_status("B", lobby))
        finally:
            observed.set()

    monkeypatch.setattr(engine, "_flush_start_records", delayed_flush)
    monkeypatch.setattr(engine._match, "_record_state", delayed_record)
    monkeypatch.setattr(engine._start_written, "wait", observed_wait)
    with ThreadPoolExecutor(2) as pool:
        response = pool.submit(respond)
        try:
            assert flushed.wait(5)
            with engine.lock:
                engine._queue_start_record("writer")
            writer = pool.submit(engine._flush_start_records)
            assert writing.wait(5)
            mono.now += 120
            pending = engine.snapshot()["start"]
            assert pending["deadline_expired"]
            assert not any(r["data"].get("phase") == "arrival" for r in start_records(path))
            response_resume.set()
            assert observed.wait(5)
            assert not response.done()
            # Snapshots remain available while responses await the timeout's fsync.
            assert engine.snapshot()["start"] == pending
        finally:
            response_resume.set()
            write_resume.set()
        if journal_error:
            for future in (writer, response):
                with pytest.raises(OSError, match="concurrent timeout journal unavailable"):
                    future.result(5)
            # The error belongs to callers waiting for that write; a later operation
            # can still retrieve valid authority without inheriting their exception.
            monkeypatch.setattr(engine._match, "_record_state", record)
            retried = engine.start_status("B", lobby)
            assert retried["launch_authorized"] and retried["go"] == pending["go"]
        else:
            writer.result(5)
            result = response.result(5)
            assert result["deadline_expired"] and result["go"] == pending["go"]
            timeouts = [r for r in start_records(path) if r["data"].get("phase") == "arrival"]
            assert len(timeouts) == 1
            assert timeouts[0]["data"]["missing"] == ["A", "B"]
            assert timeouts[0]["data"]["lobby_id"] == lobby


@pytest.mark.parametrize("outcome", ["expiry", "cancel", "rematch", "shutdown", "journal_error"])
def test_p12_continuation_rechecks_after_final_expiry_write(coordinator, monkeypatch, outcome):
    engine, _, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    mono.now += 120
    writing, resume = Event(), Event()
    record = engine._match._record_state

    def delayed(data, side=None):
        if data.get("start") == "timeout" and data.get("phase") == "arrival":
            writing.set()
            assert resume.wait(5)
            if outcome == "journal_error":
                raise OSError("final continuation journal unavailable")
        record(data, side)
        if data.get("start") == "go":
            # The first flush crosses the independent arrival deadline; the response
            # must reconcile and durably write that fact before returning authority.
            mono.now = engine._arrival_deadline

    monkeypatch.setattr(engine._match, "_record_state", delayed)
    monkeypatch.setattr(engine._match, "shutdown", lambda: True)
    with ThreadPoolExecutor(1) as pool:
        response = pool.submit(engine.continue_start, lobby)
        try:
            assert writing.wait(5)
            waiting = engine.snapshot()["start"]
            assert waiting["deadline_expired"] and waiting["go"]
            assert waiting["degraded_causes"] == [{
                "cause": "timeout_continuation", "phase": "readiness", "missing": ["B"]}]
            assert not response.done()
            if outcome == "cancel":
                for _ in range(3):
                    engine.action("cancel")
                engine._cancel_state()
                assert restart_coordinator(engine, monkeypatch) != lobby
            elif outcome == "rematch":
                engine._match.enter_phase("over")
                assert restart_coordinator(engine, monkeypatch, rematch=True) != lobby
            elif outcome == "shutdown":
                assert engine.shutdown()
                assert engine.shutdown()
            elif outcome == "expiry":
                mono.now += 120
            fresh = engine.snapshot()["start"]
        finally:
            resume.set()
        if outcome == "journal_error":
            with pytest.raises(OSError, match="final continuation journal unavailable"):
                response.result(5)
        elif outcome == "expiry":
            result = response.result(5)
            assert result == engine.snapshot()["start"]
            assert result["go"] == waiting["go"] and result["deadline_expired"]
            assert engine.start_status("B", lobby)["launch_authorized"]
        else:
            with pytest.raises(ActionRefused):
                response.result(5)
            assert engine.snapshot()["start"] == fresh
            assert not engine._go_delivered
            assert engine._local_prepared is engine._local_preparing is None
            assert engine._local_dispatching is engine._local_launch_go is engine._local_waiter is None
            assert fresh["go"] is None and not fresh["deadline_expired"]
            assert fresh["degraded_causes"] == []
            assert not any(fresh["explicit_ready"].values())
    facts = start_records(path)
    assert [r["data"]["start"] for r in facts] == [
        "ready", "timeout", "continue", "go"] + ([] if outcome == "journal_error" else ["timeout"])
    assert all(r["data"]["lobby_id"] == lobby for r in facts)
    assert [(r["data"]["phase"], r["data"]["missing"]) for r in facts
            if r["data"]["start"] == "timeout"] == [
        ("readiness", ["B"])] + ([] if outcome == "journal_error" else [("arrival", ["A", "B"])])
    records = [json.loads(line) for line in path.read_text().splitlines()]
    invalidations = [r for r in records if r["data"].get("start_invalidated")]
    assert len(invalidations) == int(outcome in ("cancel", "rematch", "shutdown"))
    if invalidations:
        assert invalidations[0]["data"]["lobby_id"] == lobby
    for secret in ("secret-A", "secret-B", "secret-token-A", "secret-token-B"):
        assert secret not in path.read_text()


@pytest.mark.parametrize("operation", ["ready", "status", "continue", "go"])
@pytest.mark.parametrize("failure_timing", ["before_wait", "while_waiting"])
def test_p12_caller_observes_its_record_error_from_another_writer(
    coordinator, monkeypatch, operation, failure_timing,
):
    engine, _, mono, _ = coordinator
    lobby = open_coordinator(engine)
    if operation in ("continue", "go"):
        engine.submit_ready("A", lobby)
    if operation in ("status", "continue"):
        mono.now += 120
    if operation == "continue":
        engine.snapshot()  # The force owns continue/go, independently of timeout.
    queued, flush_resume, writing, write_resume, waiting = (Event() for _ in range(5))
    flush = engine._flush_start_records
    record = engine._match._record_state
    condition_wait = engine._start_written.wait
    target = {"ready": "ready", "status": "timeout", "continue": "continue", "go": "go"}[operation]

    def delayed_flush(*, wait=False):
        if wait and not queued.is_set():
            queued.set()
            assert flush_resume.wait(5)
        return flush(wait=wait)

    def failed_record(data, side=None):
        if data.get("start") == target:
            writing.set()
            assert write_resume.wait(5)
            raise OSError("caller-owned journal unavailable")
        record(data, side)

    def observed_wait(timeout=None):
        waiting.set()
        return condition_wait(timeout)

    monkeypatch.setattr(engine, "_flush_start_records", delayed_flush)
    monkeypatch.setattr(engine._match, "_record_state", failed_record)
    monkeypatch.setattr(engine._start_written, "wait", observed_wait)
    with ThreadPoolExecutor(2) as pool:
        call = (lambda: engine.continue_start(lobby)) if operation == "continue" else (
            lambda: (engine.start_status if operation == "status" else engine.submit_ready)(
                "B" if operation == "go" else "A", lobby))
        producer = pool.submit(call)
        try:
            assert queued.wait(5)
            writer = pool.submit(engine.snapshot)
            assert writing.wait(5)
            assert engine.snapshot()["start"]["lobby_id"] == lobby
            if failure_timing == "while_waiting":
                flush_resume.set()
                assert waiting.wait(5)
            write_resume.set()
            with pytest.raises(OSError, match="caller-owned journal unavailable"):
                writer.result(5)
        finally:
            write_resume.set()
            flush_resume.set()
        with pytest.raises(OSError, match="caller-owned journal unavailable"):
            producer.result(5)
    assert not engine._start_writing


@pytest.mark.parametrize("outcome", ["expiry", "rematch"])
def test_p12_late_ready_queue_preserves_exact_order_and_origin(coordinator, monkeypatch, outcome):
    from test_phase4 import CoordinatorMatch

    engine, wall, mono, path = coordinator
    mono.now = 0
    old = open_coordinator(engine)
    mono.now = 10
    engine.submit_ready("A", old)
    mono.now = 130
    writing, resume = Event(), Event()
    record = engine._match._record_state
    replacement = None
    poll_waiting = Event()
    condition_wait = engine._start_written.wait

    def observed_wait(timeout=None):
        poll_waiting.set()
        return condition_wait(timeout)

    def delayed(data, side=None):
        if data.get("start") == "timeout" and data.get("phase") == "readiness":
            writing.set()
            assert resume.wait(5)
        record(data, side)

    monkeypatch.setattr(engine._match, "_record_state", delayed)
    monkeypatch.setattr(engine._start_written, "wait", observed_wait)
    try:
        with ThreadPoolExecutor(2) as pool:
            response = pool.submit(engine.submit_ready, "B", old)
            try:
                assert writing.wait(5)
                go = engine.snapshot()["start"]["go"]
                assert go
                mono.now = 250
                barrier = Barrier(12)

                def read(_):
                    barrier.wait(5)
                    return engine.snapshot()["start"]

                # The response writer waits while twelve readers observe the same expiry.
                with ThreadPoolExecutor(12) as readers:
                    statuses = list(readers.map(read, range(12)))
                assert all(s["deadline_expired"] and s["go"] == go for s in statuses)
                assert all(s["timeout_missing"] == ["A", "B"] for s in statuses)
                poll = pool.submit(engine.start_status, "A", old)
                assert poll_waiting.wait(5)
                assert not poll.done()
                if outcome == "rematch":
                    engine._match.enter_phase("over")
                    replacement = CoordinatorMatch(engine, path.parent / "replacement", wall)
                    engine._match = replacement
                    new = restart_coordinator(engine, monkeypatch, rematch=True)
                    assert new != old
                    fresh = engine.snapshot()["start"]
                    assert fresh["go"] is None and not fresh["deadline_expired"]
                    assert fresh["degraded_causes"] == []
                    assert not any(fresh["explicit_ready"].values())
            finally:
                resume.set()
            if outcome == "rematch":
                for future in (response, poll):
                    with pytest.raises(ActionRefused):
                        future.result(5)
                assert engine.snapshot()["start"] == fresh
                assert engine._go_delivered == set()
                assert engine._local_prepared is engine._local_preparing is None
                assert engine._local_dispatching is engine._local_launch_go is engine._local_waiter is None
            else:
                result = response.result(5)
                assert result["launch_authorized"] and result["go"] == go
                assert poll.result(5)["go"] == go
                for _ in range(12):
                    for side in SIDES:
                        assert engine.submit_ready(side, old)["go"] == go
                engine._match.observe(A="late-A", B="late-B")
                assert engine.state.start.start_eligible()
        facts = start_records(path)
        assert [(r["data"], r["side"]) for r in facts] == [
            ({"start": "ready", "lobby_id": old}, "A"),
            ({"start": "timeout", "lobby_id": old, "phase": "readiness", "missing": ["B"]}, None),
            ({"start": "ready", "lobby_id": old}, "B"),
            ({"start": "go", "lobby_id": old, "go": go}, None),
            ({"start": "timeout", "lobby_id": old, "phase": "arrival", "missing": ["A", "B"]}, None),
        ]
        if replacement is not None:
            before = path.read_bytes()
            assert start_records(replacement._journal.path) == []
            engine.submit_ready("A", new)
            assert [(r["data"], r["side"]) for r in start_records(replacement._journal.path)] == [
                ({"start": "ready", "lobby_id": new}, "A")]
            assert path.read_bytes() == before
            records = [json.loads(line) for line in path.read_text().splitlines()]
            invalidations = [r["data"] for r in records if r["data"].get("start_invalidated")]
            assert invalidations == [{"start_invalidated": True, "lobby_id": old, "cause": "over"}]
        for secret in ("secret-A", "secret-B", "secret-token-A", "secret-token-B"):
            assert secret not in path.read_text()
    finally:
        if replacement is not None:
            replacement.close()


def test_p12_concurrent_force_actions_and_polls_share_one_durable_go_and_spawn(
    native_local, local_observation, monkeypatch,
):
    from doubles.waiting import wait_until

    engine, mono, calls, _ = native_local
    lobby = engine.state.start.lobby_id
    engine._prepare_local(lobby)
    engine.submit_ready("A", lobby)
    mono.now += 120
    barrier = Barrier(12)
    writing, resume = Event(), Event()
    record = local_observation._record_state

    def delayed(data, side=None):
        if data.get("start") == "go":
            writing.set()
            assert resume.wait(5)
        record(data, side)

    def act(index):
        barrier.wait(5)
        if index % 4 == 0:
            try:
                engine.continue_start(lobby)
                return "force", True
            except ActionRefused:
                return "force", False
        if index % 4 == 1:
            return "ready", engine.action("ready")[0]
        if index % 4 == 2:
            return "poll", engine.start_status("B", lobby)
        return "duplicate", engine.submit_ready("A", lobby)

    monkeypatch.setattr(local_observation, "_record_state", delayed)
    with ThreadPoolExecutor(12) as pool:
        futures = [pool.submit(act, index) for index in range(12)]
        try:
            assert writing.wait(5)
            waiting = engine.snapshot()["start"]
            go = waiting["go"]
            assert go
            assert engine.start_status("B", lobby)["go"] == go
            mono.now += 120
            assert engine.snapshot()["start"]["deadline_expired"]
            assert calls == []
        finally:
            resume.set()
        results = [future.result(5) for future in futures]
    wait_until(lambda: engine._local_waiter is None, what="forced local waiter finished")
    assert sum(kind == "force" and result is True for kind, result in results) == 1
    assert len(calls) == 1
    cause = {"cause": "timeout_continuation", "phase": "readiness", "missing": ["B"]}
    public = engine.snapshot()["start"]
    assert public["degraded_causes"] == [cause] and public["degraded"]
    assert public["explicit_ready"] == {"A": True, "B": False}
    assert public["go"] == go and public["deadline_expired"]
    facts = start_records(local_observation._journal.path)
    assert [(r["data"]["start"], r["side"]) for r in facts] == [
        ("ready", "A"), ("timeout", None), ("continue", None), ("go", None), ("timeout", None)]
    assert facts[1]["data"] == {"start": "timeout", "lobby_id": lobby, "phase": "readiness", "missing": ["B"]}
    assert facts[2]["data"] == {"start": "continue", "lobby_id": lobby, **cause}
    assert facts[-1]["data"] == {"start": "timeout", "lobby_id": lobby, "phase": "arrival", "missing": ["A", "B"]}
    for _ in range(3):
        engine.action("cancel")
    engine._cancel_state()
    records = [json.loads(line) for line in local_observation._journal.path.read_text().splitlines()]
    invalidations = [r["data"] for r in records if r["data"].get("start_invalidated")
                     and r["data"]["lobby_id"] == lobby]
    assert invalidations == [{"start_invalidated": True, "lobby_id": lobby, "cause": "cancel"}]
    assert engine._go_delivered == set()
    assert engine._local_prepared is engine._local_preparing is None
    assert engine._local_dispatching is engine._local_launch_go is engine._local_waiter is None
    for secret in ("secret-A", "secret-B", "secret-token-A", "secret-token-B"):
        assert secret not in local_observation._journal.path.read_text()


# P15: render the service's live state, including ordinary late progress and real decisions.
def assert_p15_waiting_safety(html):
    assert "Once a player connects, their world runs and can injure them before countdown." in html
    assert 'data-action="cancel"' in html
    assert '>Cancel start</button>' in html
    for claim in ("frozen", "freeze", "invisible", "invulnerable", "protected",
                  "protection", "cannot be hurt", "cannot injure", "cannot take damage"):
        assert claim not in html.lower()


@pytest.mark.parametrize("phase", ["readiness", "arrival"])
def test_p15_actual_windows_render_119_120_130_and_late_progress(coordinator, phase):
    from test_phase3_p9f21 import run_lobby_ui

    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    if phase == "arrival":
        engine.submit_ready("B", lobby)
        engine.start_status("A", lobby)  # Actual delivery, so A's arrival is ordinary.
    origin = mono.now
    snapshots = []
    for elapsed in (119, 120, 130):
        mono.now = origin + elapsed
        if phase == "arrival" and elapsed == 130:
            engine._match.observe(A='<élève & "ami">')
        snapshot = engine.snapshot()
        start = snapshot["start"]
        assert start["phase"] == phase
        assert start["remaining_s"] == max(0, 120 - elapsed)
        assert start["deadline_expired"] is (elapsed >= 120)
        assert start["pending_decision"] is None and not start["degraded"]
        snapshots.append(snapshot)
    records = start_records(path)
    results = run_lobby_ui(snapshots, ["continue-start"] * 3)
    for elapsed, result in zip((119, 120, 130), results):
        html = result["html"]
        assert_p15_waiting_safety(html)
        actionable = phase == "readiness" and elapsed >= 120
        assert html.count('data-action="continue-start"') == int(actionable)
        assert result["requests"] == ([{
            "path": "/api/action", "body": {"action": "continue_start", "lobby_id": lobby,
            "decision": {"cause": "timeout_continuation", "missing": ["B"]}}}] if actionable else [])
        if elapsed == 119:
            assert "Remaining: 1 s (service)" in html
            assert "Still waiting" not in html
        else:
            missing = "A, B" if phase == "arrival" and elapsed == 120 else "B"
            kind = "connections" if phase == "arrival" else "readiness"
            assert f"Still waiting: {phase}; missing {kind}: {missing}" in html
            assert 'id="start-remaining"' not in html
        if actionable:
            assert "Force readiness" in html
            assert 'aria-describedby="start-decision-label">Continue in degraded mode</button>' in html
        for stale_label in ("Timeout latched", "Degraded start", "host decision", "failed"):
            assert stale_label.lower() not in html.lower()
        if engine.state.config["mode"] == "host":
            label = "Waiting for opponent readiness" if phase == "readiness" else "Starting the game"
            assert f'disabled>{label}</button>' in html
            if actionable:
                assert ('You can keep waiting or use Continue in degraded mode below to force readiness.'
                        in html)
            else:
                assert 'below to force readiness' not in html
        else:
            assert 'data-action="open-game"' not in html
            assert 'class="primary' not in html
    assert start_records(path) == records
    if phase == "arrival":
        assert snapshots[-1]["start"]["timeout_missing"] == ["A", "B"]
        assert "&lt;élève &amp; &quot;ami&quot;&gt;" in results[-1]["html"]
        engine._match.observe(B="late-B")
    else:
        engine.submit_ready("B", lobby)  # Late ordinary readiness issues go automatically.
    progressed = engine.snapshot()
    [result] = run_lobby_ui([progressed], ["continue-start"])
    assert "Once a player connects, their world runs and can injure them before countdown." in result["html"]
    assert result["requests"] == []
    assert "Common go: issued" in result["html"]
    assert "Degraded start" not in result["html"] and "host decision" not in result["html"]
    assert 'data-action="continue-start"' not in result["html"]
    if engine.state.config["mode"] == "host":
        assert 'disabled>Starting the game</button>' in result["html"]
    assert not progressed["start"]["degraded_causes"]
    facts = start_records(path)
    assert sum(r["data"]["start"] == "go" for r in facts) == 1
    assert not any(r["data"]["start"] == "continue" for r in facts)


def test_p15_expired_readiness_guidance_tracks_current_missing_sides(coordinator):
    from test_phase3_p9f21 import run_lobby_ui

    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    mono.now += 120
    expired = engine.snapshot()
    mono.now += 10
    engine.submit_ready("A", lobby)
    current = engine.snapshot()
    assert current["start"]["timeout_missing"] == ["A", "B"]
    first, second = run_lobby_ui([expired, current])
    assert "Still waiting: readiness; missing readiness: A, B" in first["html"]
    assert "Still waiting: readiness; missing readiness: B" in second["html"]
    for result in (first, second):
        assert_p15_waiting_safety(result["html"])
        assert "Force readiness" in result["html"]
        assert "host decision" not in result["html"]
        assert "Degraded start" not in result["html"]


@pytest.mark.parametrize("elapsed", [0, 120, 130])
@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize("windows_locale", [False, True])
def test_p15_two_bypass_approvals_precede_separate_current_readiness_force(
    coordinator, monkeypatch, elapsed, explicit, windows_locale,
):
    import subprocess

    from test_phase3_p9f21 import run_lobby_ui

    if windows_locale:
        monkeypatch.setattr(subprocess, "_text_encoding", lambda: "cp1252")
    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    origin = mono.now
    engine._match.observe(A='<élève & "ami">', B="<ancien>")
    if explicit:
        engine.submit_ready("A", lobby)
        engine.submit_ready("B", lobby)
    mono.now = origin + elapsed

    def render(click=False):
        snapshot = engine.snapshot()
        [result] = run_lobby_ui([snapshot], ["continue-start"] if click else [])
        html = result["html"]
        if snapshot["start"]["phase"] in ("readiness", "arrival"):
            assert_p15_waiting_safety(html)
        else:
            assert "Once a player connects, their world runs and can injure them before countdown." in html
        assert "Degraded start" in html
        assert "Legacy/manual bypass (side A)" in html
        assert "Legacy/manual bypass (side B)" in html
        assert "<ancien>" not in html and "&lt;ancien&gt;" in html
        if snapshot["players"]["A"]:
            assert "&lt;élève &amp; &quot;ami&quot;&gt;" in html
        return snapshot, result

    for side in SIDES:
        snapshot, result = render(click=True)
        assert snapshot["start"]["pending_decision"] == {"cause": "legacy_bypass", "side": side}
        assert f"Approve bypass for side {side}" in result["html"]
        assert 'aria-describedby="start-decision-label">Continue in degraded mode</button>' in result["html"]
        assert "Force readiness" not in result["html"]
        assert result["html"].count('data-action="continue-start"') == 1
        body = {"action": "continue_start", "lobby_id": lobby,
                "decision": {"cause": "legacy_bypass", "side": side}}
        assert result["requests"] == [{"path": "/api/action", "body": body}]
        engine.continue_start(lobby)
        if side == "A" and not explicit:
            engine._match.observe(A=None)  # Approved implicit readiness requires current presence.
    if not explicit:
        snapshot, result = render()
        assert snapshot["start"]["pending_decision"] is None
        assert snapshot["start"]["implicit_ready"] == {"A": False, "B": True}
        assert snapshot["start"]["go"] is None
        assert "host decision required" not in result["html"]
        if elapsed == 0:
            assert 'data-action="continue-start"' not in result["html"]
            mono.now = origin + 130
        snapshot, result = render(click=True)
        assert "Still waiting: readiness; missing readiness: A" in result["html"]
        assert "Force readiness" in result["html"]
        assert "Approve bypass" not in result["html"]
        body = {"action": "continue_start", "lobby_id": lobby,
                "decision": {"cause": "timeout_continuation", "missing": ["A"]}}
        assert result["requests"] == [{"path": "/api/action", "body": body}]
        engine.continue_start(lobby)
    snapshot, result = render(click=True)
    go = snapshot["start"]["go"]
    assert go and snapshot["start"]["phase"] in ("arrival", "complete")
    assert result["requests"] == []
    assert 'data-action="continue-start"' not in result["html"]
    causes = [{"cause": "legacy_bypass", "side": side} for side in SIDES]
    if not explicit:
        causes.append({"cause": "timeout_continuation", "phase": "readiness", "missing": ["A"]})
        assert "Timeout continuation (readiness; missing: A)" in result["html"]
        mono.now += 130
        snapshot, result = render(click=True)
        assert "Still waiting: arrival; missing connections: A" in result["html"]
        assert snapshot["start"]["go"] == go and result["requests"] == []
        assert 'data-action="continue-start"' not in result["html"]
    assert snapshot["start"]["degraded_causes"] == causes
    assert snapshot["start"]["explicit_ready"] == dict.fromkeys(SIDES, explicit)
    facts = start_records(path)
    assert sum(r["data"]["start"] == "go" for r in facts) == 1
    assert [r["side"] for r in facts if r["data"].get("cause") == "bypass_continuation"] == list(SIDES)
    forces = [r["data"] for r in facts if r["data"].get("cause") == "timeout_continuation"]
    assert forces == ([] if explicit else [{"start": "continue", "lobby_id": lobby, **causes[-1]}])


@pytest.mark.parametrize("phase", ["readiness", "arrival"])
@pytest.mark.parametrize("elapsed", [119, 120, 130])
def test_p15_waiting_cancel_dispatches_before_and_after_expiry(coordinator, monkeypatch, phase, elapsed):
    from test_phase3_p9f21 import run_lobby_ui

    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    monkeypatch.setattr(engine._match, "shutdown", lambda: True)
    if phase == "arrival":
        engine.submit_ready("A", lobby)
        engine.submit_ready("B", lobby)
    mono.now += elapsed
    snapshot = engine.snapshot()
    [result] = run_lobby_ui([snapshot], ["cancel"])
    assert_p15_waiting_safety(result["html"])
    assert result["requests"] == [{"path": "/api/action", "body": {"action": "cancel", "lobby_id": lobby}}]
    assert engine.action(result["requests"][0]["body"]["action"])[0]
    assert engine.snapshot()["start"]["phase"] == "terminated"
    with pytest.raises(ActionRefused):
        engine.continue_start(lobby)
    facts = start_records(path)
    assert sum(r["data"]["start"] == "go" for r in facts) == int(phase == "arrival")
    assert not any(r["data"]["start"] == "continue" for r in facts)


@pytest.mark.parametrize("elapsed", [119, 120, 130])
def test_p15_post_go_bypass_cause_never_offers_approval_or_arrival_force(coordinator, elapsed):
    from test_phase3_p9f21 import run_lobby_ui

    engine, wall, mono, path = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    go = engine.submit_ready("B", lobby)["go"]  # Only B has actually received go.
    mono.now += elapsed
    engine._match.observe(A='<élève & "ami">')
    snapshot = engine.snapshot()
    assert snapshot["start"]["pending_decision"] is None
    assert snapshot["start"]["degraded_causes"] == [{"cause": "legacy_bypass", "side": "A"}]
    [result] = run_lobby_ui([snapshot], ["continue-start"])
    html = result["html"]
    assert_p15_waiting_safety(html)
    assert "Degraded start" in html and "Legacy/manual bypass (side A)" in html
    assert "&lt;élève &amp; &quot;ami&quot;&gt;" in html
    assert 'data-action="continue-start"' not in html and result["requests"] == []
    assert "host decision" not in html
    assert engine.start_status("B", lobby)["go"] == go
    assert engine.snapshot()["start"]["deadline"] == snapshot["start"]["deadline"]
    with pytest.raises(ActionRefused):
        engine.continue_start(lobby)
    assert sum(r["data"]["start"] == "go" for r in start_records(path)) == 1
    assert not any(r["data"]["start"] == "continue" for r in start_records(path))


def test_connected_guest_only_recovers_go_after_disconnect(coordinator):
    engine, _, _, _ = coordinator
    lobby = open_coordinator(engine)
    engine.submit_ready("A", lobby)
    go = engine.submit_ready("B", lobby)["go"]
    assert go
    engine._match.observe(B="guest")
    status = engine.start_status("B", lobby)
    assert status["connected"] and not status["launch_authorized"] and status["go"] is None
    engine._match.observe(B=None)
    retry = engine.start_status("B", lobby)
    assert retry["launch_authorized"] and retry["go"] == go


def test_double_click_cannot_force_another_decision(coordinator):
    from test_phase3_p9f21 import run_lobby_ui

    engine, _, mono, _ = coordinator
    lobby = open_coordinator(engine)
    engine._match.observe(A="manual")
    mono.now += 121
    [page] = run_lobby_ui([engine.snapshot()], ["continue-start"])
    body = page["requests"][0]["body"]
    for action in ("cancel", "ready", "continue_start"):
        assert not engine.action(action, {**body, "action": action, "lobby_id": "obsolete"})[0]
    assert not engine.action("continue_start", {"action": "continue_start"})[0]
    assert engine.action("continue_start", body)[0]
    assert not engine.action("continue_start", body)[0]
    start = engine.snapshot()["start"]
    assert start["lobby_id"] == lobby and start["go"] is None
    assert start["implicit_ready"] == {"A": True, "B": False}


def test_countdown_can_be_cancelled_while_waiting_for_a_return():
    from test_phase3_p9f21 import run_lobby_ui

    [page] = run_lobby_ui([{
        "phase": "countdown", "clock": {"remaining_s": 0, "countdown": 0},
        "players": {"A": None, "B": "guest"}, "start": {"lobby_id": "active"},
        "servers": {"A": "suspect", "B": "restarting"}, "score": {"A": 0, "B": 0},
    }], ["cancel"])
    assert "Waiting for side A" in page["html"]
    assert "unresponsive" in page["html"] and "restarting…" in page["html"]
    assert 'data-action="cancel"' in page["html"]
    assert page["requests"][0]["body"] == {"action": "cancel", "lobby_id": "active"}
