"""Moteur de règles : chargement strict des tables (presets) et évaluation.

`load_table` refuse tout ce qui sort du schéma de la spec, avec un message français
nommant la règle, ou la section hors règle, et le champ. Les bornes viennent de
`limits`, le catalogue a la forme de `service/effects.json`.

`RuleEvaluator` évalue une table validée pour un camp, sans horloge, fichier ni réseau.
`MatchCore` y ajoute la grille de ticks, les budgets, les files de lots et la fin de
match : il ne lit ni horloge, ni fichier, ni réseau, et rend ses enregistrements dans
l'ordre d'écriture du journal.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from bisect import bisect_left, bisect_right, insort
from collections import deque
from collections.abc import Callable, Collection, Mapping, MutableMapping
from dataclasses import dataclass, field, replace
from fractions import Fraction
from functools import partial
from typing import Any, NoReturn

from . import paths
from .protocol import PROTOCOL_VERSION
from .weapons import START_WEAPONS

RUNTIME_PATH = paths.resource_root() / "service" / "runtime.json"
EFFECTS_PATH = paths.resource_root() / "service" / "effects.json"

ALLOWED_MODS = ["duelcore"]
ALLOWED_SOURCE = "server"
SIDES = ("A", "B")
TARGETS = ("self", "opponent")
MS_PER_S = 1000
KILL_ATOM = "zombie_kill"
DUEL_ORIGIN = "duel"
CMD_RESULT = "cmd_result"
CMD_RESULT_IGNORED = "cmd_result_ignored"
PLAYER_DEATH = "player_death"
RESTARTING = "restarting"
# Absents de la commande : `target` devient le camp visé, `cap_per_min` reste au budget.
NON_COMMAND_PARAMS = ("target", "cap_per_min")
# Cadence des sprinters (P9F5) : le k-ième zombie d'un pop chez un camp devient un sprinter
# quand `floor(k·pct/100)` passe un entier. Clé de table facultative : absente, aucun sprinter.
SPRINTER_PERCENT = "sprinter_percent"
PERCENT = 100
POP_KIND = "spawn_pop"
SPRINTER_KIND = "spawn_sprinter"
# Pops dispersés et ciblage à l'apparition (P9F8) : clés de table facultatives, recopiées
# telles quelles dans chaque commande de pop, que le mod lit avec un repli sûr (0, 0).
# `spacing` : cases minimales entre deux zombies du lot ; `aggro` : poids du ciblage, 0 = aucun.
SPACING = "spacing"
MAX_SPACING = 20
AGGRO = "aggro"
# Uniforme des zombies de pop (P9F19) : nom recopié tel quel jusqu'à `addZombiesInOutfit`.
# `random`, ou la clé absente (journal d'avant P9F19), laisse le tirage du jeu. La liste
# proposée vit dans `service/settings.py` ; ici, seule la forme du nom est contrôlée.
OUTFIT = "outfit"
OUTFIT_RE = re.compile(r"[A-Za-z0-9_]{1,64}")
# Sexe des zombies de pop (P9F25) : pourcentage de femelles, sixième argument
# d'`addZombiesInOutfit`. Sans la clé, la commande n'en porte pas et le jeu tire le sexe.
SEX = "sex"
POP_SETTINGS = (SPACING, AGGRO, OUTFIT, SEX)
POP_KINDS = (POP_KIND, SPRINTER_KIND)
# Règle directe (P9F9) : « quand on reçoit kill, on fait pop 10, direct ». Chaque atome reçu
# la déclenche, zombie du duel compris, et ses lots partent au tick même, hors de tout budget
# (`threats_per_minute`, `per_effect_cooldown_s`, `concurrent_effects`) qu'ils n'entament pas
# non plus ; `cap_per_min` y est refusé. Seule borne : `DIRECT_SAFETY`, technique, hors table.
DIRECT = "direct"
# Clé de `runtime.json` : unités directes admises par camp visé sur `rate_window_s`. Absente
# (journal d'avant P9F9), aucune borne : une telle table n'a pas de règle directe.
DIRECT_SAFETY = "direct_units_per_window"

TABLE_KEYS = (
    "id",
    "label",
    "tagline",
    "duration_s",
    "day_length",
    "mods",
    "atoms",
    "rules",
    "modifiers",
    "budget",
    "score",
    "disconnect_grace_s",
    "summary",
)
OPTIONAL_TABLE_KEYS = ("start_weapon", "count_vehicle_kills", SPRINTER_PERCENT, *POP_SETTINGS)
BOUNDED_PARAMS = {
    "n": (1, "max_n"),
    "warn_s": (0, "max_warn_s"),
    "radius": (1, "max_radius"),
    "duration_s": (1, "max_effect_duration_s"),
    "cap_per_min": (1, "max_cap_per_min"),
}

_ID = r"[a-z0-9_]+"
IDENTIFIER_RE = re.compile(_ID)
_POSITIVE = r"[1-9][0-9]*"
WHEN_RE = re.compile(
    rf"atom\((?P<atom>{_ID})\)"
    rf"(?:\.count\((?P<count>{_POSITIVE})\)\.within\((?P<within>{_POSITIVE})s\))?"
    rf"(?:\.and\(not atom\((?P<absent>{_ID})\)\.within\((?P<absent_within>{_POSITIVE})s\)\))?"
    rf"(?:\.then\(atom\((?P<then>{_ID})\), within=(?P<then_within>{_POSITIVE})s\))?"
)


class TableError(ValueError):
    """Table refusée : le message, en français, nomme la règle ou la section et le champ."""


@dataclass(frozen=True)
class When:
    """AST d'un `when` : une base, puis une absence et une série facultatives."""

    atom: str
    count: int | None = None
    within_s: int | None = None
    absent_atom: str | None = None
    absent_within_s: int | None = None
    then_atom: str | None = None
    then_within_s: int | None = None

    @property
    def is_single_atom(self) -> bool:
        return self.count is None and self.absent_atom is None and self.then_atom is None

    @property
    def atoms(self) -> tuple[str, ...]:
        cited = (self.atom, self.absent_atom, self.then_atom)
        return tuple(atom for atom in cited if atom is not None)


@dataclass(frozen=True)
class FiredEffect:
    """Effet à soumettre aux budgets : `params` porte `kind` et le `n` modifié."""

    target: str
    params: Mapping[str, Any]
    cap_per_min: int | None = None
    defender_bonus: bool = False
    direct: bool = False


@dataclass(frozen=True)
class FiredRule:
    """Déclenchement d'une règle, `event` étant l'événement qui l'a provoqué."""

    rule: str
    side: str
    event: Mapping[str, Any]
    multipliers: Mapping[str, float]
    effects: tuple[FiredEffect, ...]


@dataclass
class _RuleState:
    """État d'une règle pour un camp, les dates étant des `te` en ms, triés.

    Toute base se ramène à `need` occurrences tenant dans `span_ms` : un atome est un
    compte sans fenêtre (`None`), de `every` ou de 1. Une occurrence dont l'absence
    échoue reste donc en attente. `spent` garde les `b` qui ont déclenché.
    """

    rule: Mapping[str, Any]
    when: When
    need: int
    span_ms: int | None
    occurrences: list[int] = field(default_factory=list)
    arms: list[int] = field(default_factory=list)
    followers: list[int] = field(default_factory=list)
    spent: list[int] = field(default_factory=list)


@dataclass
class _Lot:
    """Effets en attente sous une même clé : `params` porte `kind` et le `n` cumulé.

    `rule` et `event` viennent de l'effet qui a créé le lot, `oldest_t_ms` de son
    événement le plus ancien, qui peut être arrivé après en retard (D8).
    """

    params: dict[str, Any]
    rule: str
    event: Mapping[str, Any]
    oldest_t_ms: int


@dataclass
class _RunningEffect:
    """Effet en cours sur `target` ; `release_ms` reste nul jusqu'à son `cmd_result`."""

    target: str
    duration_ms: int
    timeout_ms: int
    release_ms: int | None = None
    # Effet d'une règle directe : il ne compte pas dans `concurrent_effects`.
    direct: bool = False


def load_runtime() -> dict:
    with open(RUNTIME_PATH, encoding="utf-8") as fh:
        runtime = json.load(fh)
    go_timing_seconds(runtime)
    guest_wait_seconds(runtime)
    return runtime


GO_TIMING_DEFAULTS = {"go_timeout_s": 120, "go_poll_s": 1, "go_request_timeout_s": 5}


def go_timing_seconds(runtime: Mapping[str, Any]) -> dict[str, float]:
    """Durées de départ finies, strictement positives ; ne modifie pas le runtime.

    Même validation de durée que `idle_quit_seconds`, sauf que zéro est refusé.
    Les valeurs absentes prennent les défauts livrés, y compris pour un runtime injecté.
    Aucun réglage UPnP n'est lu ni changé ici.
    """
    timings = {}
    for key, default in GO_TIMING_DEFAULTS.items():
        value = runtime.get(key, default)
        if type(value) is not int and type(value) is not float:
            _fail("runtime.json", key, "nombre attendu")
        try:
            finite = math.isfinite(value)
        except OverflowError:
            finite = False
        if not finite:
            # Ne pas convertir en texte un entier arbitrairement grand : même son repr
            # peut échouer, et masquerait alors la clé fautive.
            _fail("runtime.json", key, "nombre fini attendu")
        if value <= 0:
            _fail("runtime.json", key, "nombre strictement positif attendu")
        timings[key] = float(value)
    return timings


GUEST_WAIT_DEFAULT_S = 900
GUEST_WAIT_MAX_S = 3600


def guest_wait_seconds(runtime: Mapping[str, Any]) -> float:
    """Budget invité indépendant, fini et dans ]0, 3600] ; ne modifie pas le runtime."""
    key = "guest_wait_s"
    value = runtime.get(key, GUEST_WAIT_DEFAULT_S)
    if type(value) is not int and type(value) is not float:
        _fail("runtime.json", key, "nombre attendu")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        _fail("runtime.json", key, "nombre fini attendu")
    if not 0 < value <= GUEST_WAIT_MAX_S:
        _fail("runtime.json", key,
              f"nombre strictement positif et au plus égal à {GUEST_WAIT_MAX_S} attendu")
    return float(value)


# Arrêt sur inactivité (P9F4) : la valeur livrée quand `runtime.json` ne la donne pas.
IDLE_QUIT_KEY = "idle_quit_s"
IDLE_QUIT_DEFAULT_S = 120


def idle_quit_seconds(runtime: Mapping[str, Any]) -> float:
    """Rend `idle_quit_s` validé : un nombre fini positif, ou exactement 0 (jamais d'arrêt).

    Comme les autres durées : ni booléen, ni texte, ni `inf`/`NaN` (`1e999` se lit `inf`), ni
    entier trop grand pour un flottant. Un négatif est refusé, il ne vaut pas « jamais ».
    """
    value = runtime.get(IDLE_QUIT_KEY, IDLE_QUIT_DEFAULT_S)
    where = "runtime.json"
    if type(value) is not int and type(value) is not float:
        _fail(where, IDLE_QUIT_KEY, f"nombre attendu, reçu {value!r}")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        _fail(where, IDLE_QUIT_KEY, f"nombre fini attendu, reçu {value!r}")
    if value < 0:
        _fail(where, IDLE_QUIT_KEY, f"0 ou un nombre positif attendu, reçu {value}")
    return float(value)


def load_effects() -> dict:
    with open(EFFECTS_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def rules_hash(table: Mapping[str, Any]) -> str:
    """SHA-256 du JSON canonique : clés triées, sans espace, UTF-8."""
    canonical = json.dumps(table, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def parse_when(text: Any) -> When:
    """Analyse un `when` selon la grammaire exacte ; compte et durées valent au moins 1."""
    match = WHEN_RE.fullmatch(text) if isinstance(text, str) else None
    if match is None:
        raise TableError(f"expression hors grammaire : {text!r}")
    groups = match.groupdict()
    try:
        numbers = {
            name: None if groups[name] is None else int(groups[name])
            for name in ("count", "within", "absent_within", "then_within")
        }
    except ValueError as exc:  # entier au-delà de ce que `int` accepte de convertir
        raise TableError(f"expression hors grammaire : {text!r}") from exc
    return When(
        atom=groups["atom"],
        count=numbers["count"],
        within_s=numbers["within"],
        absent_atom=groups["absent"],
        absent_within_s=numbers["absent_within"],
        then_atom=groups["then"],
        then_within_s=numbers["then_within"],
    )


def load_table(
    raw: Any,
    catalog: Mapping[str, Any],
    limits: Mapping[str, Any],
    file_stem: str | None = None,
    active_atoms: Collection[str] | None = None,
) -> dict:
    """Valide `raw` et en rend une copie, de même contenu donc de même `rules_hash`.

    `file_stem`, obligatoire pour un fichier livré, impose `id`. `active_atoms` restreint
    le catalogue aux atomes retenus à la clôture de la fenêtre de contrat : la table, déjà
    passée par `narrow_table`, peut alors n'avoir plus ni règle ni point, jamais plus d'atome.
    """
    where = "section table"
    _check_keys(raw, where, "", TABLE_KEYS, OPTIONAL_TABLE_KEYS)
    _check_header(raw, where, file_stem)
    if "start_weapon" in raw:
        _check_text(raw["start_weapon"], where, "start_weapon")
        if raw["start_weapon"] not in START_WEAPONS:
            _fail(where, "start_weapon", "arme de départ inconnue")
    if "count_vehicle_kills" in raw and not isinstance(raw["count_vehicle_kills"], bool):
        _fail(where, "count_vehicle_kills", "booléen attendu")
    if SPRINTER_PERCENT in raw:
        _check_int(raw[SPRINTER_PERCENT], where, SPRINTER_PERCENT, 0, PERCENT)
    if SPACING in raw:
        _check_int(raw[SPACING], where, SPACING, 0, MAX_SPACING)
    if AGGRO in raw:
        _check_unit(raw[AGGRO], where, AGGRO)
    if OUTFIT in raw:
        _check_outfit(raw[OUTFIT], where, OUTFIT)
    if SEX in raw:
        _check_int(raw[SEX], where, SEX, 0, PERCENT)
    atoms = _check_atoms(raw["atoms"], catalog, active_atoms)
    _check_budget(raw["budget"], limits)
    narrowed = active_atoms is not None
    _check_score(raw["score"], atoms, narrowed)
    _check_modifiers(raw["modifiers"], atoms, catalog, limits)
    _check_rules(raw["rules"], atoms, catalog, limits, narrowed)
    return copy.deepcopy(raw)


def narrow_table(table: Mapping[str, Any], withdrawn: Collection[str]) -> dict:
    """Rend la table jouée sans les atomes retirés, ni rien de ce qui en dépend.

    Une règle qui en cite un disparaît, absence comprise : `not atom(x)` serait toujours
    vrai sur un atome que plus rien ne compte. Le combo disparaît de même, sans quoi il ne
    retomberait plus. `summary`, texte libre sans lien aux règles, décrirait ce qui ne se joue
    plus : une ligne dit le retrait à sa place. `table` reste intacte, et un atome qu'elle
    n'a jamais eu ne change rien, donc rien au hash de la table rendue.
    """
    gone = set(withdrawn)
    narrowed = copy.deepcopy(dict(table))
    if removed := sorted(gone & set(table["atoms"])):
        narrowed["summary"] = [f"Table réduite, sans {', '.join(removed)}"]
    narrowed["atoms"] = [atom for atom in table["atoms"] if atom not in gone]
    narrowed["rules"] = [
        rule for rule in narrowed["rules"] if not gone & set(parse_when(rule["when"]).atoms)
    ]
    points = narrowed["score"]["points"]
    narrowed["score"]["points"] = {k: v for k, v in points.items() if k not in gone}
    combo = narrowed["modifiers"].get("combo")
    if combo is not None and gone & {combo["on"], combo["reset_on"]}:
        del narrowed["modifiers"]["combo"]
    return narrowed


def _fail(where: str, field: str, reason: str) -> NoReturn:
    raise TableError(f"{where}, champ « {field} » : {reason}")


def _join(prefix: str, key: Any) -> str:
    return f"{prefix}.{key}" if prefix else str(key)


def _check_keys(
    obj: Any,
    where: str,
    field: str,
    required: Collection[str],
    optional: Collection[str] = (),
) -> None:
    if not isinstance(obj, dict):
        _fail(where, field or "table", "objet attendu")
    for key in obj:
        if key not in required and key not in optional:
            _fail(where, _join(field, key), "clé inconnue")
    for key in required:
        if key not in obj:
            _fail(where, _join(field, key), "champ obligatoire manquant")


def _check_int(
    value: Any, where: str, field: str, minimum: int, maximum: int | None = None
) -> None:
    if type(value) is not int:
        _fail(where, field, f"entier attendu, reçu {value!r}")
    if value < minimum or (maximum is not None and value > maximum):
        bounds = f"au moins {minimum}" if maximum is None else f"de {minimum} à {maximum}"
        _fail(where, field, f"entier {bounds} attendu, reçu {value}")


def _check_number(
    value: Any, where: str, field: str, minimum: float, *, exclusive: bool = False
) -> None:
    if type(value) is not int and (type(value) is not float or not math.isfinite(value)):
        _fail(where, field, f"nombre attendu, reçu {value!r}")
    if value < minimum or (exclusive and value == minimum):
        floor = f"supérieur à {minimum}" if exclusive else f"d'au moins {minimum}"
        _fail(where, field, f"nombre {floor} attendu, reçu {value}")


def _check_unit(value: Any, where: str, field: str) -> None:
    """Nombre fini de 0 à 1 ; un booléen n'en est pas un, même si Python le compte."""
    if type(value) is not int and (type(value) is not float or not math.isfinite(value)):
        _fail(where, field, f"nombre fini de 0 à 1 attendu, reçu {value!r}")
    if not 0 <= value <= 1:
        _fail(where, field, f"nombre de 0 à 1 attendu, reçu {value}")


def _check_outfit(value: Any, where: str, field: str) -> None:
    if not isinstance(value, str) or OUTFIT_RE.fullmatch(value) is None:
        _fail(where, field, f"nom d'uniforme [A-Za-z0-9_]{{1,64}} attendu, reçu {value!r}")


def _check_text(value: Any, where: str, field: str) -> None:
    if not isinstance(value, str) or not value:
        _fail(where, field, f"chaîne non vide attendue, reçu {value!r}")


def _check_identifier(value: Any, where: str, field: str) -> None:
    if not isinstance(value, str) or IDENTIFIER_RE.fullmatch(value) is None:
        _fail(where, field, f"identifiant [a-z0-9_]+ attendu, reçu {value!r}")


def _check_list(value: Any, where: str, field: str) -> None:
    if not isinstance(value, list) or not value:
        _fail(where, field, f"liste non vide attendue, reçu {value!r}")


def _check_header(raw: dict, where: str, file_stem: str | None) -> None:
    _check_identifier(raw["id"], where, "id")
    if file_stem is not None and raw["id"] != file_stem:
        _fail(where, "id", f"« {raw['id']} » diffère du nom de fichier « {file_stem} »")
    _check_text(raw["label"], where, "label")
    _check_text(raw["tagline"], where, "tagline")
    _check_int(raw["duration_s"], where, "duration_s", 1)
    _check_int(raw["disconnect_grace_s"], where, "disconnect_grace_s", 1)
    day_length = raw["day_length"]
    if type(day_length) is not int or str(day_length) not in load_runtime()["day_length_minutes"]:
        _fail(where, "day_length", f"clé de la table DayLength attendue, reçu {day_length!r}")
    if raw["mods"] != ALLOWED_MODS:
        _fail(where, "mods", f"exactement {ALLOWED_MODS} attendu, reçu {raw['mods']!r}")
    _check_list(raw["summary"], where, "summary")
    for index, line in enumerate(raw["summary"]):
        if not isinstance(line, str):
            _fail(where, f"summary[{index}]", f"chaîne attendue, reçu {line!r}")


def _check_atoms(
    atoms: Any, catalog: Mapping[str, Any], active_atoms: Collection[str] | None
) -> set[str]:
    where = "section atoms"
    _check_list(atoms, where, "atoms")
    seen: set[str] = set()
    for index, atom in enumerate(atoms):
        field = f"atoms[{index}]"
        if not isinstance(atom, str):
            _fail(where, field, f"atome attendu, reçu {atom!r}")
        if atom in seen:
            _fail(where, field, f"atome « {atom} » cité deux fois")
        declared = catalog["atoms"].get(atom)
        if declared is None:
            _fail(where, field, f"atome « {atom} » absent du catalogue")
        if declared.get("source") != ALLOWED_SOURCE:
            source = declared.get("source")
            _fail(where, field, f"atome « {atom} » de source « {source} », non autoritaire")
        if active_atoms is not None and atom not in active_atoms:
            _fail(where, field, f"atome « {atom} » retiré, absent des atomes actifs du match")
        seen.add(atom)
    return seen


def _check_budget(budget: Any, limits: Mapping[str, Any]) -> None:
    where = "section budget"
    keys = ("threats_per_minute", "concurrent_effects", "per_effect_cooldown_s")
    _check_keys(budget, where, "", keys)
    _check_int(
        budget["threats_per_minute"],
        where,
        "threats_per_minute",
        1,
        limits["max_threats_per_minute"],
    )
    _check_int(
        budget["concurrent_effects"],
        where,
        "concurrent_effects",
        1,
        limits["max_concurrent_effects"],
    )
    _check_int(budget["per_effect_cooldown_s"], where, "per_effect_cooldown_s", 0)


def _check_score(score: Any, atoms: set[str], narrowed: bool = False) -> None:
    where = "section score"
    _check_keys(score, where, "", ("points",))
    points = score["points"]
    if not isinstance(points, dict) or not (points or narrowed):
        _fail(where, "points", f"objet non vide attendu, reçu {points!r}")
    for atom, value in points.items():
        field = f"points.{atom}"
        if atom not in atoms:
            _fail(where, field, f"atome « {atom} » absent de atoms")
        _check_int(value, where, field, 0)


def _check_modifiers(
    modifiers: Any, atoms: set[str], catalog: Mapping[str, Any], limits: Mapping[str, Any]
) -> None:
    _check_keys(modifiers, "section modifiers", "", (), ("combo", "score_gap"))
    if "combo" in modifiers:
        where = "section modifiers.combo"
        combo = modifiers["combo"]
        _check_keys(combo, where, "", ("per", "max", "on", "reset_on"))
        _check_number(combo["per"], where, "per", 0, exclusive=True)
        _check_number(combo["max"], where, "max", 1)
        for field in ("on", "reset_on"):
            if not isinstance(combo[field], str) or combo[field] not in atoms:
                _fail(where, field, f"atome de atoms attendu, reçu {combo[field]!r}")
    if "score_gap" in modifiers:
        where = "section modifiers.score_gap"
        gap = modifiers["score_gap"]
        _check_keys(gap, where, "", ("when_gt", "attacker", "defender_bonus"))
        _check_int(gap["when_gt"], where, "when_gt", 0)
        _check_number(gap["attacker"], where, "attacker", 0, exclusive=True)
        _check_effect(
            gap["defender_bonus"], where, "defender_bonus", catalog, limits, allow_target=False
        )


def _check_rules(
    rules: Any,
    atoms: set[str],
    catalog: Mapping[str, Any],
    limits: Mapping[str, Any],
    narrowed: bool = False,
) -> None:
    if not (narrowed and rules == []):
        _check_list(rules, "section rules", "rules")
    seen: set[str] = set()
    for index, rule in enumerate(rules):
        named = isinstance(rule, dict) and isinstance(rule.get("id"), str)
        where = f"règle « {rule['id']} »" if named else f"règle n°{index + 1}"
        _check_keys(rule, where, "", ("id", "when", "effects"), ("every", "sides", DIRECT))
        _check_identifier(rule["id"], where, "id")
        if rule["id"] in seen:
            _fail(where, "id", "identifiant déjà utilisé dans la table")
        seen.add(rule["id"])
        _check_when(rule, where, atoms)
        if "sides" in rule:
            _check_sides(rule["sides"], where)
        _check_list(rule["effects"], where, "effects")
        for position, effect in enumerate(rule["effects"]):
            _check_effect(effect, where, f"effects[{position}]", catalog, limits)
        if DIRECT in rule:
            _check_direct(rule, where)


def _check_direct(rule: dict, where: str) -> None:
    """Une règle directe vaut `true` et ne porte aucun plafond : sa borne est hors de la table."""
    if rule[DIRECT] is not True:
        _fail(where, DIRECT, f"true attendu, reçu {rule[DIRECT]!r}")
    for position, effect in enumerate(rule["effects"]):
        if "cap_per_min" in effect:
            field = f"effects[{position}].cap_per_min"
            _fail(where, field, "interdit sur une règle directe : rien ne tronque son lot")


def _check_when(rule: dict, where: str, atoms: set[str]) -> None:
    try:
        when = parse_when(rule["when"])
    except TableError as exc:
        _fail(where, "when", str(exc))
    for atom in when.atoms:
        if atom not in atoms:
            _fail(where, "when", f"atome « {atom} » absent de atoms")
    if "every" in rule:
        if not when.is_single_atom:
            _fail(where, "every", "permis seulement sur un when réduit à un atome seul")
        _check_int(rule["every"], where, "every", 1)


def _check_sides(sides: Any, where: str) -> None:
    _check_list(sides, where, "sides")
    for index, side in enumerate(sides):
        if side not in SIDES or sides.index(side) != index:
            _fail(where, f"sides[{index}]", f"« A » ou « B » sans doublon attendu, reçu {side!r}")


def _check_effect(
    effect: Any,
    where: str,
    field: str,
    catalog: Mapping[str, Any],
    limits: Mapping[str, Any],
    *,
    allow_target: bool = True,
) -> None:
    if not isinstance(effect, dict):
        _fail(where, field, f"objet effet attendu, reçu {effect!r}")
    kind_field = f"{field}.kind"
    if "kind" not in effect:
        _fail(where, kind_field, "champ obligatoire manquant")
    kind = effect["kind"]
    if not isinstance(kind, str):
        _fail(where, kind_field, f"nom d'effet attendu, reçu {kind!r}")
    if kind == "combo_reset":
        _fail(where, kind_field, "combo_reset n'est pas un effet de table : voir modifiers.combo")
    declared = catalog["effects"].get(kind)
    if declared is None:
        _fail(where, kind_field, f"effet « {kind} » absent du catalogue")
    if not declared["table"]:
        _fail(where, kind_field, f"« {kind} » est une commande de service, interdite en table")
    optional = [key for key in declared["optional"] if allow_target or key != "target"]
    _check_keys(effect, where, field, ("kind", *declared["required"]), optional)
    for key, value in effect.items():
        if key != "kind":
            _check_param(key, value, where, f"{field}.{key}", catalog, limits)


def _check_param(
    key: str,
    value: Any,
    where: str,
    field: str,
    catalog: Mapping[str, Any],
    limits: Mapping[str, Any],
) -> None:
    if key in BOUNDED_PARAMS:
        minimum, limit = BOUNDED_PARAMS[key]
        _check_int(value, where, field, minimum, limits[limit])
    elif key == "distance":
        _check_distance(value, where, field, limits)
    elif key == OUTFIT:
        _check_outfit(value, where, field)
    elif key == SEX:
        _check_int(value, where, field, 0, PERCENT)
    elif key == "items":
        _check_items(value, where, field, catalog, limits)
    elif key == "target":
        if value not in TARGETS:
            _fail(where, field, f"« self » ou « opponent » attendu, reçu {value!r}")
    else:
        _fail(where, field, "paramètre sans validation dans le chargeur")


def _check_distance(value: Any, where: str, field: str, limits: Mapping[str, Any]) -> None:
    if not isinstance(value, list) or len(value) != 2:
        _fail(where, field, f"[min, max] attendu, reçu {value!r}")
    _check_int(value[0], where, f"{field}[0]", limits["min_distance"], limits["max_distance"])
    _check_int(value[1], where, f"{field}[1]", value[0], limits["max_distance"])


def _check_items(
    items: Any,
    where: str,
    field: str,
    catalog: Mapping[str, Any],
    limits: Mapping[str, Any],
) -> None:
    _check_list(items, where, field)
    if len(items) > limits["max_supply_entries"]:
        maximum = limits["max_supply_entries"]
        _fail(where, field, f"au plus {maximum} entrées attendues, reçu {len(items)}")
    seen: set[str] = set()
    for index, entry in enumerate(items):
        path = f"{field}[{index}]"
        _check_keys(entry, where, path, ("item", "count"))
        item = entry["item"]
        if not isinstance(item, str) or item not in catalog["supply_items"]:
            _fail(where, f"{path}.item", f"objet {item!r} absent de supply_items")
        if item in seen:
            _fail(where, f"{path}.item", f"objet « {item} » cité deux fois")
        seen.add(item)
        _check_int(entry["count"], where, f"{path}.count", 1, limits["max_item_count"])


def _exact(value: int | float) -> Fraction:
    """Valeur décimale écrite dans la table, sans l'erreur du flottant binaire (D7)."""
    return Fraction(str(value))


def sprinter_ranks(first: int, count: int, percent: int) -> list[int]:
    """Rangs `k` de `[first, first + count[` qui sont des sprinters, à `percent` %.

    `k` est un sprinter quand `floor(k·pct/100) > floor((k−1)·pct/100)` : à 1 % le 100e, le
    200e… ; à 3 % le 34e, le 67e, le 100e. L'arrondi se répartit au lieu de dériver, sans
    tirage : la partie se rejoue à l'identique.
    """
    return [
        k
        for k in range(first, first + count)
        if k * percent // PERCENT > (k - 1) * percent // PERCENT
    ]


def _opponent(side: str) -> str:
    return SIDES[1 - SIDES.index(side)]


def _rule_state(rule: Mapping[str, Any]) -> _RuleState:
    when = parse_when(rule["when"])
    if when.count is not None:
        return _RuleState(rule, when, when.count, when.within_s * MS_PER_S)
    return _RuleState(rule, when, rule.get("every", 1), None)


def excluded_vehicle_kill(event: Mapping[str, Any], count_vehicle_kills: bool) -> bool:
    """Un ancien journal sans indicateur conserve tous ses kills."""
    return (
        not count_vehicle_kills
        and event["kind"] == KILL_ATOM
        and event.get("data", {}).get("in_vehicle") is True
    )


class RuleEvaluator:
    """Règles et modificateurs d'un camp, sur une table validée par `load_table`.

    `scores`, partagé par les évaluateurs des deux camps, associe chaque camp à son
    score ; chacun n'y crédite que le sien. Les fenêtres restent triées par `te` : un
    événement en retard s'y insère à sa place, quel que soit l'ordre de traitement.
    """

    def __init__(self, table: Mapping[str, Any], side: str, scores: MutableMapping[str, int]):
        self.side = side
        self.combo_series = 0
        self._scores = scores
        self._points = table["score"]["points"]
        self._count_vehicle_kills = table.get("count_vehicle_kills", False)
        self._atoms = frozenset(table["atoms"])
        self._combo = table["modifiers"].get("combo")
        self._gap = table["modifiers"].get("score_gap")
        self._rules = [
            _rule_state(rule) for rule in table["rules"] if side in rule.get("sides", SIDES)
        ]
        self._history: dict[str, list[int]] = {
            state.when.absent_atom: [] for state in self._rules if state.when.absent_atom
        }

    def feed(self, event: Mapping[str, Any], te_ms: int) -> list[FiredRule]:
        """Traite un événement et rend les règles déclenchées, dans l'ordre de la table.

        Le score et le combo sont mis à jour avant l'évaluation. Tout atome accepté
        réévalue les règles, une règle ne se déclenchant qu'une fois par événement : ce
        qui reste réalisable attend l'événement suivant. Un `beat` ou un `caps` n'est
        pas un atome et ne réévalue rien.
        """
        kind = event["kind"]
        if event["side"] != self.side or te_ms < 0:
            return []
        # Le journal conserve le fait brut pour l'attribution et le rejeu.
        if excluded_vehicle_kill(event, self._count_vehicle_kills):
            return []
        self._scores[self.side] += self._points.get(kind, 0)
        if kind not in self._atoms:
            return []
        states = self._rules
        duel_spawn = kind == KILL_ATOM and event["data"].get("origin") == DUEL_ORIGIN
        if duel_spawn:
            # Le zombie d'un duel ne nourrit ni combo, ni absence, ni règle ordinaire : seule
            # une règle directe le compte, puisque chaque kill reçu y est un lot (P9F9).
            states = [state for state in self._rules if state.rule.get(DIRECT)]
        else:
            self._update_combo(kind)
            self._record_history(kind, te_ms)
        self._record(kind, te_ms, states)
        return [self._fire(state, event) for state in states if self._fires(state, te_ms)]

    def _update_combo(self, kind: str) -> None:
        if self._combo is None:
            return
        if kind == self._combo["reset_on"]:
            self.combo_series = 0
        elif kind == self._combo["on"]:
            self.combo_series += 1

    def _record_history(self, kind: str, te_ms: int) -> None:
        if kind in self._history:
            insort(self._history[kind], te_ms)

    def _record(self, kind: str, te_ms: int, states: list[_RuleState]) -> None:
        for state in states:
            if kind == state.when.atom:
                insort(state.occurrences, te_ms)
            if kind == state.when.then_atom:
                insort(state.followers, te_ms)

    def _fires(self, state: _RuleState, te_ms: int) -> bool:
        instant = self._realise(state, te_ms)
        if state.when.then_atom is None:
            return instant is not None
        if instant is not None and not self._already_disarmed(state, instant):
            insort(state.arms, instant)
        return self._series_fires(state)

    def _realise(self, state: _RuleState, te_ms: int) -> int | None:
        """Consomme les `need` occurrences les plus anciennes qui réalisent la base.

        Rend l'instant de réalisation : `te_ms`, ou la dernière occurrence si l'événement
        traité est en retard sur elle. Une absence en échec ne consomme rien. Une série
        passe aussi par ici : sa base est consommée à l'armement.
        """
        dates, need, span = state.occurrences, state.need, state.span_ms
        first = 0 if span is None else bisect_left(dates, te_ms - span)
        for start in range(first, len(dates) - need + 1):
            instant = max(te_ms, dates[start + need - 1])
            if span is not None and instant - dates[start] > span:
                continue
            if self._absence_holds(state.when, instant):
                del dates[start : start + need]
                return instant
        return None

    def _absence_holds(self, when: When, instant: int) -> bool:
        if when.absent_atom is None:
            return True
        dates = self._history[when.absent_atom]
        oldest = instant - when.absent_within_s * MS_PER_S
        return bisect_left(dates, oldest) == bisect_right(dates, instant)

    def _already_disarmed(self, state: _RuleState, instant: int) -> bool:
        """Dit si un `b` déjà retenu tombe dans `[t, t+D]` d'une réalisation traitée après lui.

        Traitée avant ce `b`, elle aurait été désarmée par lui : l'ordre de traitement ne
        doit pas lui rendre un armement.
        """
        index = bisect_left(state.spent, instant)
        window = state.when.then_within_s * MS_PER_S
        return index < len(state.spent) and state.spent[index] <= instant + window

    def _series_fires(self, state: _RuleState) -> bool:
        """Cherche un `b` dans `]t, t+D]` d'un armement, et désarme s'il y en a un.

        Chaque réalisation garde son intervalle : leur union est l'échéance repoussée. Un
        intervalle dépassé ne peut plus retenir qu'un `b` en retard, daté à l'intérieur.
        Une réalisation postérieure au `b` retenu reste armée.
        """
        window = state.when.then_within_s * MS_PER_S
        for armed_at in state.arms:
            index = bisect_right(state.followers, armed_at)
            if index < len(state.followers) and state.followers[index] <= armed_at + window:
                follower = state.followers.pop(index)
                insort(state.spent, follower)
                state.arms = [date for date in state.arms if date > follower]
                return True
        return False

    def _multipliers(self) -> dict[str, Fraction]:
        multipliers: dict[str, Fraction] = {}
        if self._combo is not None:
            grown = 1 + _exact(self._combo["per"]) * self.combo_series
            multipliers["combo"] = min(_exact(self._combo["max"]), grown)
        if self._gap is not None:
            gap = self._scores[self.side] - self._scores[_opponent(self.side)]
            if gap > self._gap["when_gt"]:
                multipliers["score_gap"] = _exact(self._gap["attacker"])
        return multipliers

    def _fire(self, state: _RuleState, event: Mapping[str, Any]) -> FiredRule:
        multipliers = self._multipliers()
        product = math.prod(multipliers.values(), start=Fraction(1))
        declared = state.rule["effects"]
        direct = bool(state.rule.get(DIRECT))
        effects = [self._resolve(effect, product, direct) for effect in declared]
        if "score_gap" in multipliers and any("n" in effect for effect in declared):
            bonus = self._resolve(self._gap["defender_bonus"], Fraction(1), False)
            effects.append(replace(bonus, defender_bonus=True))
        return FiredRule(
            rule=state.rule["id"],
            side=self.side,
            event=event,
            multipliers={name: float(value) for name, value in multipliers.items()},
            effects=tuple(effects),
        )

    def _resolve(
        self, effect: Mapping[str, Any], product: Fraction, direct: bool
    ) -> FiredEffect:
        params = {
            key: copy.deepcopy(value)
            for key, value in effect.items()
            if key not in NON_COMMAND_PARAMS
        }
        if "n" in params:
            params["n"] = max(1, math.floor(params["n"] * product))
        target = self.side if effect.get("target") == "self" else _opponent(self.side)
        return FiredEffect(target, params, effect.get("cap_per_min"), direct=direct)


class MatchCore:
    """Cœur déterministe d'un match : horloge à ticks, évaluation, budgets et fin.

    Tout se compte en millisecondes entières depuis `t0_ms` et en index de tick, `mt`
    n'étant calculé qu'à la sortie. `t_ms` date les événements et ne cadence jamais les
    ticks. Un enregistrement a les arguments de `Journal.write` : `type`, `data`, `side`
    et `mt`. `reserve_seq` agit tout de suite, car une sonde part hors de tout tick.

    `result` reste nul jusqu'à la fin du match, dont `match_end` est le dernier
    enregistrement : passé ce tick, plus rien ne s'exécute et `mt` ne bouge plus (D11).
    """

    def __init__(
        self,
        table: Mapping[str, Any],
        runtime: Mapping[str, Any],
        catalog: Mapping[str, Any],
        t0_ms: int,
        duration_s: int,
    ):
        self.scores = {side: 0 for side in SIDES}
        self.catalog = catalog
        self.duration_s = duration_s
        self.result: Mapping[str, Any] | None = None
        self._t0_ms = t0_ms
        self._tick_ms = runtime["tick_ms"]
        self._rate_window_ms = runtime["rate_window_s"] * MS_PER_S
        self._max_units = runtime["max_units_per_command"]
        self._cmd_timeout_ms = runtime["cmd_result_timeout_s"] * MS_PER_S
        budget = table["budget"]
        self._threats_per_window = budget["threats_per_minute"]
        self._concurrent_effects = budget["concurrent_effects"]
        self._cooldown_ms = budget["per_effect_cooldown_s"] * MS_PER_S
        self._evaluators = {side: RuleEvaluator(table, side, self.scores) for side in SIDES}
        # Cadence des sprinters (P9F5) : `None` sans la clé, et alors `rule_fired` reste tel quel.
        self._sprinter_percent: int | None = table.get(SPRINTER_PERCENT)
        # Zombies de pop admis par camp visé depuis le début du match : le dernier `k` donné.
        self._popped = {side: 0 for side in SIDES}
        # Réglages de pop (P9F8, P9F19), ajoutés aux seules commandes de pop, hors des clés de lot.
        self._pop_settings = {key: table[key] for key in POP_SETTINGS if key in table}
        self._tick = -1
        self._events: list[Mapping[str, Any]] = []
        self._inputs: list[Callable[[], None]] = []
        self._submitted_end: Mapping[str, Any] | None = None
        self._may_conclude = True
        self._ending: Mapping[str, Any] | None = None
        self._records: list[dict[str, Any]] = []
        # Un dict garde l'ordre d'insertion : c'est la file FIFO, indexée par clé de lot.
        self._lots: dict[str, dict[str, _Lot]] = {side: {} for side in SIDES}
        # Lots des règles directes, servis à chaque tick hors budget : jamais derrière une tête
        # de `_lots` bloquée, jamais cumulés avec elle.
        self._direct_lots: dict[str, dict[str, _Lot]] = {side: {} for side in SIDES}
        # Borne technique des règles directes, hors table : `None` sans la clé au runtime.
        self._direct_safety: int | None = runtime.get(DIRECT_SAFETY)
        # Unités directes admises `(tick en ms, unités)` par camp visé, sur `rate_window_s`.
        self._direct_admitted: dict[str, deque[tuple[int, int]]] = {
            side: deque() for side in SIDES
        }
        self._running: dict[int, _RunningEffect] = {}
        # Commandes écrites sans `cmd_result` reçu, `cmd_timeout` ou non : `seq` → cible.
        self._unanswered: dict[int, str] = {}
        # Unités admises `(tick en ms, unités)` par camp auteur, règle et rang de l'effet.
        self._admitted: dict[tuple[str, str, int], deque[tuple[int, int]]] = {}
        self._restarting: set[str] = set()
        self._last_sent: dict[tuple[str, str], int] = {}
        self._sent: dict[str, deque[int]] = {side: deque() for side in SIDES}
        self._last_seq = 0
        # Dernier `seq` écrit hors du cœur : le résultat d'une sonde n'y concerne aucun effet.
        self._reserved_seq = 0

    @property
    def mt(self) -> float | None:
        """`mt` du dernier tick exécuté, nul avant le tick 0."""
        return None if self._tick < 0 else self._mt()

    def submit_event(self, event: Mapping[str, Any]) -> None:
        """Rattache un événement accepté, `cmd_result` compris, au prochain tick."""
        self._events.append(event)

    def submit_state(self, side: str, state: str) -> None:
        """Rattache un changement d'état du serveur `side` au prochain tick."""
        self._inputs.append(partial(self._apply_state, side, state))

    def submit_lost(self, seq: int) -> None:
        """Rattache au prochain tick la perte de la commande `seq` par un redémarrage."""
        self._inputs.append(partial(self._apply_lost, seq))

    def submit_end(self, result: Mapping[str, Any]) -> None:
        """Rattache une fin décidée par le service (D12) : seule la première compte."""
        if self._submitted_end is None:
            self._submitted_end = result

    def reserve_seq(self, seq: int) -> None:
        """Consomme le `seq` d'une commande écrite hors du cœur, comme une sonde."""
        self._last_seq = max(self._last_seq, seq)
        self._reserved_seq = max(self._reserved_seq, seq)

    def advance(self, now_ms: int) -> list[dict[str, Any]]:
        """Exécute dans l'ordre tous les ticks non clos jusqu'à l'instant courant."""
        last_tick = (now_ms - self._t0_ms) // self._tick_ms
        records: list[dict[str, Any]] = []
        while self.result is None and self._tick < last_tick:
            records += self.run_tick()
        return records

    def advance_short_of_end(self, now_ms: int) -> list[dict[str, Any]]:
        """`advance` sans rien conclure : une fin ne se décide que sur une lecture finie.

        Le tick du minuteur attend, et une mort reste en attente : une mort antérieure, encore
        non lue, doit pouvoir passer devant au tick qui conclura. Une fin soumise, elle, ne
        dépend pas de cette lecture, qu'une panne de `out` peut interdire de finir : elle clôt.
        """
        self._may_conclude = self._submitted_end is not None
        try:
            return self.advance(min(now_ms, self._t0_ms + self.duration_s * MS_PER_S - 1))
        finally:
            self._may_conclude = True

    def conclusion_due(self, now_ms: int) -> bool:
        """Dit si `advance(now_ms)` peut conclure, par le minuteur ou par une mort déjà reçue."""
        if self.result is not None:
            return False
        last_tick = (now_ms - self._t0_ms) // self._tick_ms
        timer_due = last_tick * self._tick_ms >= self.duration_s * MS_PER_S
        return timer_due or any(self._is_fatal(event) for event in self._events)

    def run_tick(self) -> list[dict[str, Any]]:
        """Exécute le tick suivant : événements, intrants, échéances, puis émission.

        Un tick de fin n'émet que les lots directs. Une mort du tick passe avant une fin
        soumise, qui passe elle-même avant le minuteur : c'est l'ordre du traitement dans le tick.
        """
        if self.result is not None:
            return []
        self._tick += 1
        self._records = []
        events, self._events = self._events, []
        if not self._may_conclude:
            # Le verdict attend les deux tampons. Suspendre aussi les actions
            # contemporaines ou postérieures à la première mort déjà observée.
            cutoff = min((e["t_ms"] for e in events if self._is_fatal(e)), default=None)
            if cutoff is not None:
                self._events = [e for e in events if e["t_ms"] >= cutoff]
                events = [e for e in events if e["t_ms"] < cutoff]
        for event in sorted(events, key=lambda e: (e["t_ms"], e["src"], e["boot"], e["seq"])):
            self._process_event(event)
        inputs, self._inputs = self._inputs, []
        for apply_input in inputs:
            apply_input()
        self._ending = self._ending or self._submitted_end
        self._release_due()
        if self._ending is None and self._now_ms >= self.duration_s * MS_PER_S:
            self._ending = self._timer_result()
        if self._ending is None:
            self._serve_queues()
        else:
            self._finish(self._ending)
        return self._records

    @property
    def _now_ms(self) -> int:
        return self._tick * self._tick_ms

    def _mt(self) -> float:
        return self._now_ms / MS_PER_S

    def _record(self, type: str, data: Mapping[str, Any], side: str | None) -> None:
        self._records.append({"type": type, "data": data, "side": side, "mt": self._mt()})

    def _is_late(self, te_ms: int) -> bool:
        """Compare `te` au dernier tick clos : au tick 0, aucun ne l'est encore."""
        return self._tick > 0 and te_ms <= self._now_ms - self._tick_ms

    def _is_fatal(self, event: Mapping[str, Any]) -> bool:
        """Dit si l'événement est une mort qui clôt le match : celle d'un camp, jusqu'au terme.

        Une mort d'avant `t0` en est une : le match ne se joue pas avec un participant mort.
        """
        is_death = event["kind"] == PLAYER_DEATH and event["side"] is not None
        return is_death and self._in_time(event["t_ms"] - self._t0_ms)

    def _in_time(self, te_ms: int) -> bool:
        """Dit si `te_ms` compte : au tick du minuteur, la lecture voit plus loin que le terme.

        Seul ce tick compare `te` au terme : avant lui, `te` peut le passer sur un saut de
        l'heure murale, et ce fait reste du match.
        """
        end_ms = self.duration_s * MS_PER_S
        return te_ms <= end_ms or self._now_ms < end_ms

    def _process_event(self, event: Mapping[str, Any]) -> None:
        kind, side = event["kind"], event["side"]
        te_ms = event["t_ms"] - self._t0_ms
        self._record(CMD_RESULT if kind == CMD_RESULT else "event", event, side)
        if self._is_late(te_ms):
            data = {
                "boot": event["boot"],
                "seq": event["seq"],
                "te": te_ms / MS_PER_S,
                "mt": self._mt(),
            }
            self._record("late_event", data, side)
        if kind == CMD_RESULT:
            self._settle(event["src"], event["data"]["seq"])
        elif side is not None and self._ending is None and self._in_time(te_ms):
            if self._is_fatal(event):
                self._ending = self._death_result(side)
            for fired in self._evaluators[side].feed(event, te_ms):
                self._apply_rule(fired)

    def _settle(self, src: str, seq: int) -> None:
        """Date la fin de l'effet `seq`, sur le seul résultat attendu de sa cible.

        Tout autre résultat est journalisé et ne libère rien : `seq` inconnu, source qui
        n'est pas la cible, doublon, ou effet déjà rendu par `cmd_timeout` ou par
        `lost_on_restart`. Un `cmd_result` tardif clôt quand même sa commande, qu'un
        redémarrage ne rendra donc pas perdue. Une sonde n'est pas un effet : son résultat
        ne regarde que le moteur.
        """
        if seq <= self._reserved_seq:
            return
        target = self._unanswered.get(seq)
        if target == src:
            del self._unanswered[seq]
            effect = self._running.get(seq)
            if effect is not None:
                effect.release_ms = self._now_ms + effect.duration_ms
                return
            reason = "already_settled"
        elif target is not None:
            reason = "wrong_source"
        elif seq <= self._last_seq:
            reason = "already_settled"
        else:
            reason = "unknown_command"
        self._record(CMD_RESULT_IGNORED, {"seq": seq, "reason": reason}, src)

    def _apply_rule(self, fired: FiredRule) -> None:
        source = fired.event
        data = {
            "rule": fired.rule,
            "event": {"src": source["src"], "boot": source["boot"], "seq": source["seq"]},
            "multipliers": dict(fired.multipliers),
        }
        self._record("rule_fired", data, fired.side)
        pops: list[tuple[int | None, int]] = []
        for rank, effect in enumerate(fired.effects):
            pops += self._enqueue(fired, effect, rank)
        if self._sprinter_percent is not None and pops:
            # Rempli après l'admission, que `cap_per_min` décide : l'enregistrement est déjà
            # à sa place, avant tout `effect_capped` de la règle. `index` est le rang `k` du
            # dernier zombie compté chez la cible, nul si `cap_per_min` a tout refusé.
            data["sprinter"] = any(sprinters for _, sprinters in pops)
            data["index"] = next((k for k, _ in reversed(pops) if k is not None), None)

    def _counts_pops(self, params: Mapping[str, Any]) -> bool:
        return self._sprinter_percent is not None and params["kind"] == POP_KIND

    def _split_pop(
        self, effect: FiredEffect, params: Mapping[str, Any], units: int
    ) -> tuple[list[tuple[Mapping[str, Any], int]], list[tuple[int, int]]]:
        """Répartit `units` zombies de pop entre `spawn_pop` et `spawn_sprinter`, total gardé.

        Rend les parts non vides, `kind` réécrit, et `(k, sprinters)` pour le journal, `k`
        étant le rang du dernier zombie compté chez la cible, ou rien hors de la cadence.
        """
        if not self._counts_pops(params):
            return [(params, units)], []
        first = self._popped[effect.target] + 1
        self._popped[effect.target] += units
        sprinters = len(sprinter_ranks(first, units, self._sprinter_percent))
        parts = [
            ({**params, "kind": POP_KIND}, units - sprinters),
            ({**params, "kind": SPRINTER_KIND}, sprinters),
        ]
        return [part for part in parts if part[1]], [(self._popped[effect.target], sprinters)]

    def _admit(self, fired: FiredRule, effect: FiredEffect, rank: int, units: int) -> int:
        """Rend les unités admises par `cap_per_min` sur `]mt − 60, mt]`, journalise le reste.

        Un camp a son propre compte : une règle s'évalue par camp, et les kills de l'un
        n'entament pas le plafond de l'autre.
        """
        admitted = self._admitted.setdefault((fired.side, fired.rule, rank), deque())
        while admitted and admitted[0][0] <= self._now_ms - self._rate_window_ms:
            admitted.popleft()
        room = max(0, effect.cap_per_min - sum(count for _, count in admitted))
        taken = min(units, room)
        if taken:
            admitted.append((self._now_ms, taken))
        if taken < units:
            data = {"rule": fired.rule, "kind": effect.params["kind"], "units": units - taken}
            self._record("effect_capped", data, effect.target)
        return taken

    def _within_safety(self, fired: FiredRule, effect: FiredEffect, units: int) -> int:
        """Rend les unités directes que la borne technique admet chez la cible sur la fenêtre.

        Ce n'est pas une règle du jeu : elle protège le serveur d'une boucle sans fin et ne se
        déclenche sur aucun rythme de kills humain. Le reste se journalise en `effect_limited`,
        avec la borne atteinte, pour que le journal dise à partir de quel volume.
        """
        admitted = self._direct_admitted[effect.target]
        while admitted and admitted[0][0] <= self._now_ms - self._rate_window_ms:
            admitted.popleft()
        room = max(0, self._direct_safety - sum(count for _, count in admitted))
        taken = min(units, room)
        if taken:
            admitted.append((self._now_ms, taken))
        if taken < units:
            data = {
                "rule": fired.rule,
                "kind": effect.params["kind"],
                "units": units - taken,
                "limit": self._direct_safety,
                "window_s": self._rate_window_ms // MS_PER_S,
            }
            self._record("effect_limited", data, effect.target)
        return taken

    def _enqueue(
        self, fired: FiredRule, effect: FiredEffect, rank: int
    ) -> list[tuple[int | None, int]]:
        """Admet l'effet, puis en crée le lot ou l'y cumule : `n` seul reste hors de la clé.

        `cap_per_min` porte sur le total du pop, sprinters compris : la part sprinter se
        découpe dans les unités admises. Rend `(k, sprinters)` d'un pop compté, sinon rien.
        """
        params = dict(effect.params)
        units = params.pop("n", None)
        if units is not None and effect.direct and self._direct_safety is not None:
            units = self._within_safety(fired, effect, units)
            if units == 0:
                return [(None, 0)] if self._counts_pops(params) else []
        if units is not None and effect.cap_per_min is not None:
            units = self._admit(fired, effect, rank, units)
            if units == 0:
                return [(None, 0)] if self._counts_pops(params) else []
        if units is None:
            self._add_to_lot(fired, effect, params, None)
            return []
        parts, pops = self._split_pop(effect, params, units)
        for part, part_units in parts:
            self._add_to_lot(fired, effect, part, part_units)
        return pops

    def _add_to_lot(
        self,
        fired: FiredRule,
        effect: FiredEffect,
        params: Mapping[str, Any],
        units: int | None,
    ) -> None:
        key = json.dumps(params, sort_keys=True)
        lots = (self._direct_lots if effect.direct else self._lots)[effect.target]
        t_ms = fired.event["t_ms"]
        lot = lots.get(key)
        if lot is None:
            # L'ordre des clés de l'effet est celui du journal : `n` y garde sa place.
            lot_params = {
                name: units if name == "n" else params[name]
                for name in effect.params
                if name in params or (name == "n" and units is not None)
            }
            lots[key] = _Lot(lot_params, fired.rule, fired.event, t_ms)
            return
        lot.oldest_t_ms = min(lot.oldest_t_ms, t_ms)
        if units is not None:
            lot.params["n"] += units
        else:
            data = {"rule": fired.rule, "kind": params["kind"]}
            self._record("effect_coalesced", data, effect.target)

    def _apply_state(self, side: str, state: str) -> None:
        self._record("state", {"server": state}, side)
        if state == RESTARTING:
            self._restarting.add(side)
        else:
            self._restarting.discard(side)

    def _apply_lost(self, seq: int) -> None:
        """Libère la place de `seq`, s'il est sans `cmd_result` et pas déjà perdu.

        `pop` tolère la place déjà rendue par `cmd_timeout`. Les fenêtres de
        `threats_per_minute` et de cooldown gardent cette commande.
        """
        target = self._unanswered.pop(seq, None)
        if target is not None:
            self._running.pop(seq, None)
            self._record("lost_on_restart", {"seq": seq}, target)

    def _release_due(self) -> None:
        """Rend les places échues, par `seq` croissant : `cmd_timeout` ou fin de `duration_s`."""
        for seq, effect in list(self._running.items()):
            if effect.release_ms is None:
                if effect.timeout_ms <= self._now_ms:
                    del self._running[seq]
                    self._record("cmd_timeout", {"seq": seq}, effect.target)
            elif effect.release_ms <= self._now_ms:
                del self._running[seq]

    def _timer_result(self) -> dict[str, Any]:
        first, second = (self.scores[side] for side in SIDES)
        if first == second:
            return {"outcome": "draw", "winner": None, "reason": "minuteur à 0, égalité"}
        winner = SIDES[0] if first > second else SIDES[1]
        return {"outcome": "win", "winner": winner, "reason": "minuteur à 0, meilleur score"}

    def _death_result(self, side: str) -> dict[str, Any]:
        reason = f"mort subite du camp {side}"
        return {"outcome": "death", "winner": _opponent(side), "reason": reason}

    def _finish(self, result: Mapping[str, Any]) -> None:
        """Envoie les lots directs, jette le reste, puis clôt le match sur son `match_end`.

        Un kill du tick de fin a déclenché sa règle directe : son lot part avec lui (P9F9).
        Seul un camp en relance le perd, faute de serveur pour le recevoir.
        """
        for target in SIDES:
            self._serve_direct(target)
        for target in SIDES:
            for lots in (self._direct_lots[target], self._lots[target]):
                for lot in lots.values():
                    units = lot.params.get("n")
                    data = {"rule": lot.rule, "kind": lot.params["kind"], "units": units}
                    self._record("effect_dropped", data, target)
                lots.clear()
        self.result = result
        self._record("match_end", {"result": result, "score": dict(self.scores)}, None)

    def _serve_direct(self, target: str) -> None:
        """Envoie les lots directs de `target` par tranches : seule une relance les retient."""
        lots = self._direct_lots[target]
        if target in self._restarting:
            return
        while lots:
            key, lot = next(iter(lots.items()))
            units = lot.params.get("n")
            if units is not None and units > self._max_units:
                lot.params["n"] = units - self._max_units
                self._send(target, lot, {**lot.params, "n": self._max_units}, direct=True)
            else:
                del lots[key]
                self._send(target, lot, lot.params, direct=True)

    def _serve_queues(self) -> None:
        """Sert A puis B, lots directs d'abord ; une tête bloquée n'arrête que sa propre file."""
        for target in SIDES:
            self._serve_direct(target)
            lots = self._lots[target]
            while lots:
                key, lot = next(iter(lots.items()))
                if not self._may_send(target, lot.params["kind"]):
                    break
                units = lot.params.get("n")
                if units is not None and units > self._max_units:
                    # Une tranche est une commande : le reste du lot garde la tête.
                    lot.params["n"] = units - self._max_units
                    self._send(target, lot, {**lot.params, "n": self._max_units})
                else:
                    del lots[key]
                    self._send(target, lot, lot.params)

    def _may_send(self, target: str, kind: str) -> bool:
        if target in self._restarting:
            return False
        last_sent = self._last_sent.get((target, kind))
        if last_sent is not None and self._now_ms - last_sent < self._cooldown_ms:
            return False
        sent = self._sent[target]
        while sent and sent[0] <= self._now_ms - self._rate_window_ms:
            sent.popleft()
        if len(sent) >= self._threats_per_window:
            return False
        running = sum(
            effect.target == target and not effect.direct for effect in self._running.values()
        )
        return running < self._concurrent_effects

    def _send(
        self, target: str, lot: _Lot, params: Mapping[str, Any], direct: bool = False
    ) -> None:
        """Écrit la commande ; un envoi direct n'entame ni cooldown, ni menaces, ni places."""
        self._last_seq += 1
        origin = {"rule": lot.rule, "boot": lot.event["boot"], "event_seq": lot.event["seq"]}
        settings = self._pop_settings if params["kind"] in POP_KINDS else {}
        command = {
            "v": PROTOCOL_VERSION,
            "seq": self._last_seq,
            **params,
            **settings,
            "origin": origin,
        }
        latency_ms = self._t0_ms + self._now_ms - lot.oldest_t_ms
        self._record("command", {"command": command, "latency_ms": latency_ms}, target)
        if not direct:
            self._last_sent[target, params["kind"]] = self._now_ms
            self._sent[target].append(self._now_ms)
        duration_ms = params.get("duration_s", 0) * MS_PER_S
        timeout_ms = self._now_ms + self._cmd_timeout_ms
        running = _RunningEffect(target, duration_ms, timeout_ms, direct=direct)
        self._running[self._last_seq] = running
        self._unanswered[self._last_seq] = target
