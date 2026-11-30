"""P10: server hold removal; retained formatting/UI and waiting harness regressions."""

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

from service.engine import held_player

UI_SCRIPT = Path(__file__).resolve().parent.parent / "ui" / "app.js"
CALLS = ["setInvulnerable", "setZombiesDontAttack", "setInvisible", "setIgnoreMovement"]


class Recorded(FreezablePlayer):
    """`FreezablePlayer` qui note aussi `setZombiesDontAttack` : les quatre appels, dans l'ordre."""

    def setZombiesDontAttack(self, shielded: bool) -> None:
        self.calls.append(("setZombiesDontAttack", shielded))
        self.shielded = shielded


def test_held_player_sentence_gives_the_count_and_the_first_missing_call():
    """La phrase du lobby : « (4/4) », ou le compte et le premier appel manquant de la séquence.
    Mutations : compter sans nommer l'appel ; nommer le dernier appel manquant au lieu du
    premier ; tenir pour complète une liste de trois appels."""
    assert held_player("invite", CALLS) == {
        "player": "invite", "calls": CALLS, "complete": True, "label": "tenu : invite (4/4)",
    }  # fmt: skip
    three = [call_ for call_ in CALLS if call_ != "setInvisible"]
    partial = held_player("invite", three)
    assert partial["label"] == "tenu : invite (3/4, setInvisible en échec)"
    assert partial["complete"] is False
    assert held_player("vu", CALLS[:2])["label"] == "tenu : vu (2/4, setInvisible en échec)"
    assert held_player("mortel", [])["label"] == "tenu : mortel (0/4, setInvulnerable en échec)"


# -- page -------------------------------------------------------------------------------------


def notice_script() -> str:
    """Le bloc de la page qui écrit les lignes « tenu : … », tel qu'il est servi."""
    script = UI_SCRIPT.read_text(encoding="utf-8").replace("\r\n", "\n")
    start = script.index("const HOLD_FAILED = ")
    return script[start : script.index("function holdNotice() {", start)]


def test_lobby_shows_the_sentence_of_each_held_player():
    """Sous l'état de tenue, une ligne par joueur rapporté, phrase du service échappée ; sur un
    camp dont la tenue est tombée, seul le joueur incomplet reste. Le bloc de la page est exécuté
    tel quel quand `node` est là ; son branchement dans `holdNotice` est lu dans le source.
    Mutations : ne plus appeler `heldPlayersNotice` dans `holdNotice` ; afficher autre chose que
    `label` ; ne pas l'échapper (`esc` retiré) ; lister les joueurs complets d'un camp refusé."""
    script = UI_SCRIPT.read_text(encoding="utf-8").replace("\r\n", "\n")
    body = script[script.index("function holdNotice() {") :]
    body = body[: body.index("\n}\n")]
    assert "const hold = (S.capabilities && S.capabilities.hold) || {};" in body
    assert body.rstrip().splitlines()[-2:] == [
        "  parts.push(heldPlayersNotice(hold));",
        "  return parts.join('');",
    ]
    block = notice_script()
    assert "${esc(entry.label)}" in block

    node = shutil.which("node") or shutil.which("nodejs")
    if node is None:
        return
    three = [call_ for call_ in CALLS if call_ != "setInvisible"]
    hold = {
        "A": {
            "status": "held",
            "players": [held_player("hote", CALLS), held_player("<invite>", three)],
        },
        "B": {
            "status": "refused",
            "players": [held_player("ancien", CALLS), held_player("vu", CALLS[:2])],
        },
    }
    harness = (
        "const esc = (s) => String(s).replace(/</g, '&lt;').replace(/>/g, '&gt;');\n"
        + block
        + f"\nconsole.log(JSON.stringify(heldPlayersNotice({json.dumps(hold)})"
        + ".split('</p>').filter(Boolean)));\n"
    )
    # Node écrit en UTF-8 ; `text=True` seul décoderait avec l'encodage local (cp1252 sous Windows).
    done = subprocess.run(
        [node, "-e", harness], capture_output=True, encoding="utf-8", timeout=30, check=True
    )
    assert json.loads(done.stdout) == [
        '<p class="notice">tenu : hote (4/4)',
        '<p class="err">tenu : &lt;invite&gt; (3/4, setInvisible en échec)',
        '<p class="err">tenu : vu (2/4, setInvisible en échec)',
    ]


def test_p9f23_held_players_notice_survives_a_windows_locale(monkeypatch):
    """Sous un encodage local cp1252 (runner Windows), la phrase rendue par Node garde son « é ».

    Mutation : `encoding="utf-8"` retiré de l'appel à Node (retour à `text=True`) fait décoder la
    sortie en cp1252, « en échec » devient « en Ã©chec » et l'égalité tombe — l'erreur de la CI
    Windows sur P9F21.
    """
    if (shutil.which("node") or shutil.which("nodejs")) is None:
        pytest.skip("node absent")
    monkeypatch.setattr(subprocess, "_text_encoding", lambda: "cp1252")

    test_lobby_shows_the_sentence_of_each_held_player()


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
