"""Waiting/start UI, UTF-8 output and retained server/waiting regressions."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest
from doubles.waiting import wait_until
from test_match import FreezablePlayer, PausedServer

UI_SCRIPT = Path(__file__).resolve().parent.parent / "ui" / "app.js"


class Recorded(FreezablePlayer):
    """`FreezablePlayer` qui note aussi `setZombiesDontAttack` : les quatre appels, dans l'ordre."""

    def setZombiesDontAttack(self, shielded: bool) -> None:
        self.calls.append(("setZombiesDontAttack", shielded))
        self.shielded = shielded


def run_lobby_ui(states: list[dict], clicks: list[str] | None = None) -> list[dict]:
    """Run the served app and its click handlers with DOM/fetch doubles, without boot/network."""
    node = shutil.which("node") or shutil.which("nodejs")
    if node is None:
        pytest.skip("node absent")
    script = UI_SCRIPT.read_text(encoding="utf-8").split("// ---------------------------------------------------------------- boot")[0]
    harness = r"""
const elements = new Map();
const handlers = [];
const document = {
  querySelector(sel) {
    if (sel.startsWith('#qr') || sel === '#idle-warning') return null;
    if (!elements.has(sel)) elements.set(sel, {addEventListener() {}, dataset: {}});
    return elements.get(sel);
  },
  addEventListener(type, fn, capture) { if (type === 'click' && !capture) handlers.push(fn); },
};
const requests = [];
const fetch = async (path, options) => {
  requests.push({path, body: JSON.parse(options.body)});
  return {json: async () => ({ok: true, state: S})};
};
""" + script + "\n" + f"const states = {json.dumps(states)}, clicks = {json.dumps(clicks or [])};\n" + r"""
(async () => {
  const results = [];
  for (let i = 0; i < states.length; i++) {
    S = Object.assign({phase: 'lobby', mode: 'mock', config: {}, invite: {}, steps: [],
      players: {}, capabilities: {}, logs: [], events: [], servers: {}}, states[i]);
    shown = null;
    renderLive();
    const html = app.innerHTML;
    const before = requests.length;
    if (clicks[i]) {
      const button = {dataset: {action: clicks[i]}};
      for (const handler of handlers) await handler({target: {closest: () => button}});
    }
    results.push({html, requests: requests.slice(before)});
  }
  process.stdout.write(JSON.stringify(results));
})().catch(err => {console.error(err); process.exitCode = 1;});
"""
    # Node always writes UTF-8, even when Python's host locale is cp1252.
    done = subprocess.run(
        [node], input=harness, capture_output=True, encoding="utf-8", timeout=30, check=True
    )
    return json.loads(done.stdout)


def render_lobbies(states: list[dict]) -> list[str]:
    return [result["html"] for result in run_lobby_ui(states)]


def test_start_view_distinguishes_explicit_implicit_and_connected_sides():
    from service.state import StartView

    start = StartView(phase="readiness", remaining_s=37.25).to_dict()
    start["explicit_ready"]["B"] = True
    start["implicit_ready"]["A"] = True
    start["connected"]["A"] = True
    [html] = render_lobbies([{"start": start, "players": {"A": "élève", "B": None}}])
    assert 'id="start-side-A"' in html and 'id="start-side-B"' in html
    assert "A — élève: explicit readiness: not ready; approved implicit readiness: yes; connected: yes" in html
    assert "B: explicit readiness: ready; approved implicit readiness: no; connected: no" in html
    assert "Start phase: readiness" in html
    assert "Remaining: 37.25 s (service)" in html
    assert "Common go: waiting" in html


def test_lobby_renders_waiting_start_and_escaped_user_content():
    from service.state import StartView

    start = StartView(phase="readiness", remaining_s=0, deadline_expired=True,
                      timeout_missing=["A", "B"], explicit_ready={"A": True, "B": False},
                      degraded=True, degraded_causes=[{"cause": "<échec>&", "side": "A"}]).to_dict()
    [html] = render_lobbies([{"start": start, "players": {"A": '<élève & "ami">'}}])
    assert "${startNotice()}${announceNotice(" in UI_SCRIPT.read_text(encoding="utf-8")
    assert "&lt;élève &amp; &quot;ami&quot;&gt;" in html
    assert "&lt;échec&gt;&amp;" in html and "<échec>" not in html
    assert "Still waiting: readiness; missing readiness: B" in html
    assert 'data-action="continue-start"' in html and "Force readiness" in html
    assert 'data-action="cancel"' in html
    assert "Once a player connects, their world runs and can injure them before countdown." in html
    assert 'id="start-remaining"' not in html
    assert "host decision is required" not in html
    assert "Degraded start" in html
    for claim in ("frozen", "invisible", "invulnerable", "protected", "cannot be hurt", "tenu :"):
        assert claim not in html.lower()


def test_p9f23_waiting_start_notice_survives_a_windows_locale(monkeypatch):
    """Exercise the actual waiting renderer under cp1252 with explicit UTF-8 Node output."""
    monkeypatch.setattr(subprocess, "_text_encoding", lambda: "cp1252")
    test_start_view_distinguishes_explicit_implicit_and_connected_sides()
    test_lobby_renders_waiting_start_and_escaped_user_content()


@pytest.mark.parametrize("phase,missing_kind", [("readiness", "readiness"), ("arrival", "connections")])
@pytest.mark.parametrize("go", [None, "issued"])
def test_timeout_label_follows_the_service_phase(phase, missing_kind, go):
    [html] = render_lobbies([{"start": {
        "phase": phase, "go": go, "deadline_expired": True, "timeout_missing": ["A", "B"],
        "explicit_ready": {"A": True, "B": False}, "connected": {"A": True, "B": False},
    }}])
    assert f"Still waiting: {phase}; missing {missing_kind}: B" in html
    assert "Timeout latched" not in html
    assert html.count('data-action="continue-start"') == int(phase == "readiness" and go is None)
    assert 'data-action="cancel"' in html


# -- P9F24 : l'attente bornée -----------------------------------------------------------------


def test_p9f24_wait_until_returns_the_value_once_a_thread_has_produced_the_state():
    """L'état vient d'un fil, après l'appel : l'attente le rend dès qu'il tient, bien avant son
    délai. Mutation : un seul relevé sans boucle (`return condition()` d'emblée) rend `None`."""
    produced: list[str] = []
    timer = threading.Timer(0.05, lambda: produced.append("sent"))
    timer.start()
    try:
        started = time.monotonic()
        # Exception P9F29 : 5 s est un délai qu'on affirme ne pas atteindre (`elapsed < 4.0`),
        # pas une patience ; `WAIT_S` réglé bas le ferait tomber à tort.
        value = wait_until(lambda: produced and produced[0], timeout_s=5.0, what="état produit")
        elapsed = time.monotonic() - started
    finally:
        timer.cancel()
        timer.join()

    assert value == "sent"
    assert elapsed < 4.0


def test_p9f24_wait_until_names_the_condition_and_the_state_seen_when_it_expires():
    """Un état jamais atteint n'est pas masqué : l'échec cite `what`, le délai et l'état vu, et
    ne vient qu'après le délai. Mutations : ôter `what` du message ; citer la valeur de la
    condition (`False`) au lieu de `observe()` ; rendre la dernière valeur au lieu d'échouer."""
    state = {"status": "off", "reason": None}
    started = time.monotonic()

    # Exception P9F29 : un délai qu'on veut voir expirer ; le message en cite la valeur.
    with pytest.raises(AssertionError) as raised:
        wait_until(
            lambda: state["status"] == "sent", timeout_s=0.05, what="tenue `sent`",
            observe=lambda: state,
        )  # fmt: skip

    assert time.monotonic() - started >= 0.05
    assert str(raised.value) == (
        "attendu en 0.05 s : tenue `sent` ; observé : {'status': 'off', 'reason': None}"
    )


def test_p9f24_wait_until_without_observer_shows_the_last_value_of_the_condition():
    """Sans `observe`, l'état cité est ce que la condition a rendu en dernier : une condition
    qui rend la valeur lue (`None`, liste vide) se diagnostique seule.
    Mutation : ne rien citer après « observé »."""
    # Exception P9F29 : un délai qu'on veut voir expirer, aussi court que possible.
    with pytest.raises(AssertionError, match=r"lien de A ; observé : \[\]$"):
        wait_until(lambda: [], timeout_s=0.02, what="lien de A")


def test_p9f24_wait_until_reads_once_more_at_the_deadline_and_never_swallows_a_failure():
    """Délai nul : la condition est tout de même lue une fois — un état déjà là n'échoue pas.
    Une exception de la condition remonte telle quelle, et une attente sans nom est refusée.
    Mutations : sortir de la boucle avant le relevé quand le délai est passé ; envelopper la
    condition d'un `except Exception` ; accepter `what=""`."""
    # Exceptions P9F29 : le délai nul est l'objet du test ; 0,5 s n'est jamais atteint, la
    # condition lève au premier relevé.
    assert wait_until(lambda: "là", timeout_s=0, what="état déjà là") == "là"

    def broken() -> bool:
        raise KeyError("capabilities")

    with pytest.raises(KeyError, match="capabilities"):
        wait_until(broken, timeout_s=0.5, what="état lisible")
    with pytest.raises(ValueError, match="what"):
        wait_until(lambda: True, what=" ")


@pytest.mark.parametrize("replace_object", [False, True])
def test_p10_late_and_returning_players_receive_no_setters_or_hold_reports(replace_object):
    server = PausedServer()
    server.fire("OnServerStarted")
    server.paused_pass()
    first = Recorded("late")
    server.online.append(first)
    server.paused_pass()
    server.online.clear()
    server.paused_pass()
    returned = Recorded("late") if replace_object else first
    server.online.append(returned)
    for _ in range(12):
        server.paused_pass()
        server.fire("OnTick")
    assert first.calls == returned.calls == []
    assert not returned.invulnerable and not returned.shielded
    assert not returned.invisible and not returned.blocked
    assert server.lines("hold_applied") == []
    assert server.lines("beat")[-1]["data"]["players"] == ["late"]


@pytest.mark.parametrize("invulnerable,invisible,blocked", [(False, False, False), (True, True, True)])
def test_p10_obsolete_world_commands_cannot_change_player_or_admin_flags(
    invulnerable, invisible, blocked,
):
    player = Recorded("admin")
    player.invulnerable, player.invisible, player.blocked = invulnerable, invisible, blocked
    server = PausedServer()
    server.online.append(player)
    server.fire("OnServerStarted")
    for seq, kind in enumerate(("hold_time", "release_time"), 1):
        server.send(seq, kind)
        server.paused_pass()
        server.paused_pass()
        assert server.result(seq) == {"seq": seq, "status": "failed", "reason": "unknown_kind"}
    assert (player.invulnerable, player.invisible, player.blocked) == (invulnerable, invisible, blocked)
    assert player.calls == []
    assert server.lines("hold_applied") == []
    assert json.loads(server.acks[-1])["seq"] == 2
