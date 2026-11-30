"""Phase 4, P1 : configuration du départ et projection publique initiale (AC10/AC14)."""

from __future__ import annotations

import json
from types import MappingProxyType

import pytest

from service.engine import Engine
from service.rules import TableError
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
