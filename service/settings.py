"""Réglages du monde et des règles, choisis avant le départ (P9F15).

Le catalogue est déclaratif : chaque champ dit sa clé, son libellé, son groupe (`monde` ou
`regles`), son type (`int`, `float`, `bool`, `range`, `choice`), ses bornes, son défaut, son unité et son
aide. La page le reçoit par `GET /api/settings` et ne connaît aucun champ.

Les clés `monde` vont dans `SandboxVars`, sauf `DayLength`, que `write_sandbox` porte déjà, et
`monde_neuf`, qui commande l'effacement des mondes. Les clés `regles` vont dans le preset
effectif, construit en mémoire : `service/presets/*.json` n'est jamais réécrit.

Deux clés de `SandboxVars` restent hors du catalogue et sont fixées à chaque départ réglé :
`ZombieLore.Speed = 4` et `ZombieLore.SprinterPercentage = 0`. Le mod compte seul ses
sprinters (`floor(k × pct / 100)`) : un second mécanisme fausserait `sprinter_percent`.

Les options énumérées de PZ (`Zombies`, `ZombieLore.*`, `StartTime`, `DayLength`) sont des
indices, pas des grandeurs : leurs bornes et leurs libellés viennent du `SandboxVars` qu'écrit
PZ 42, et `choices` les donne à la page.

Un champ `choice` (P9F19) est un choix **textuel** : ses valeurs sont des chaînes, sans borne,
et la valeur reçue doit être exactement l'une d'elles — ni casse corrigée, ni valeur approchante.

Les uniformes offerts (P9F25) ne sont plus une table écrite à la main : `OUTFIT_SELECTION` est une
sélection de noms, et chaque nom est contrôlé contre le registre du jeu installé,
`media/clothing/clothing.xml`, qui dit aussi pour quel sexe la tenue existe. Un nom absent du
registre quitte l'offre et le champ le signale (`notice`) ; un registre illisible réduit l'offre à
`random` sans empêcher le démarrage. Le registre est lu à l'import, puis relu par
`follow_game_dir` dès que le préflight retient un autre dossier du jeu. `zombie_sex` règle le
sexe des zombies envoyés, et une tenue qui n'existe que pour un sexe impose ce sexe.
"""

from __future__ import annotations

import copy
import logging
import math
import os
import threading
import xml.etree.ElementTree as ElementTree
from collections.abc import Mapping
from typing import Any

from . import paths
from .weapons import NO_WEAPON, START_WEAPONS

LOGGER = logging.getLogger(__name__)

GROUP_WORLD = "monde"
GROUP_RULES = "regles"
GROUPS = ((GROUP_WORLD, "Monde"), (GROUP_RULES, "Règles"))
# Le texte du bouton de remise : la page ne porte aucun texte de réglage.
RESET_LABEL = "Valeurs par défaut"

# Règles du preset que les réglages visent, par leur `id`.
KILL_RULE = "kill_baseline"
CARE_RULE = "hurt_supply"
POP_KIND = "spawn_pop"
CARE_ATOM = "damage_taken"
# La caisse de soin de `duel_rapide`, ajoutée telle quelle à un preset qui ne l'a pas.
CARE_RULE_BODY = {
    "id": CARE_RULE,
    "when": f"atom({CARE_ATOM})",
    "effects": [
        {
            "kind": "supply_drop",
            "distance": [25, 40],
            "warn_s": 3,
            "items": [
                {"item": "Base.Bandage", "count": 2},
                {"item": "Base.Disinfectant", "count": 1},
            ],
            "target": "self",
        }
    ],
}

# Hors du catalogue, jamais lues dans les réglages, écrites à chaque départ réglé.
LOCKED_SANDBOX = {"ZombieLore.Speed": 4, "ZombieLore.SprinterPercentage": 0}

# `Zombies` ne change les multiplicateurs de population que dans l'écran de PZ : un serveur
# dédié lit `ZombieConfig`. Valeurs relevées dans les commentaires du `SandboxVars` de PZ 42.
POPULATION = {
    1: (2.5, 3.0),
    2: (1.6, 2.0),
    3: (1.2, 1.5),
    4: (0.65, 1.0),
    5: (0.15, 0.5),
    6: (0.0, 0.0),
}
POPULATION_KEYS = ("ZombieConfig.PopulationMultiplier", "ZombieConfig.PopulationStartMultiplier")

MONTHS = (
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
)
# Indice d'option `StartTime` → heure, tel que l'écrit PZ 42.
START_HOURS = {1: 7, 2: 9, 3: 12, 4: 14, 5: 17, 6: 21, 7: 0, 8: 2, 9: 5}


def _day_label(index: int) -> str:
    minutes = {1: 15, 2: 30, 3: 60, 4: 90}.get(index, (index - 3) * 60)
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest:02d}" if rest else f"{hours} h"


def _choices(labels: Mapping[Any, str]) -> list[dict[str, Any]]:
    return [{"value": value, "label": label} for value, label in labels.items()]


def _field(key: str, label: str, group: str, type_: str, low: Any, high: Any, default: Any,
           unit: str = "", help_: str = "", labels: Mapping[Any, str] | None = None) -> dict:
    field = {
        "key": key,
        "label": label,
        "group": group,
        "type": type_,
        "min": low,
        "max": high,
        "defaut": default,
        "unit": unit,
        "help": help_,
    }
    if labels is not None:
        field["choices"] = _choices(labels)
    return field


# Uniforme des zombies envoyés (P9F19). `random` laisse le tirage du jeu : le mod passe `nil`.
# Les autres valeurs sont des noms d'uniformes de PZ, recopiés tels quels jusqu'à
# `addZombiesInOutfit` : d'abord les combinaisons colorées, puis les tenues repérables, puis les
# déguisements. Ce n'est qu'une sélection (P9F25) : seuls les noms que porte le registre du jeu
# sont offerts, et le libellé reçoit la mention du sexe quand la tenue n'existe que pour un seul.
OUTFIT_DEFAULT = "Police"
OUTFIT_RANDOM = "random"
OUTFIT_RANDOM_LABEL = "Aléatoire (tirage du jeu)"
OUTFIT_SELECTION = {
    "ShellSuit_Pink": "Combinaison rose",
    "ShellSuit_Blue": "Combinaison bleue",
    "ShellSuit_Green": "Combinaison verte",
    "ShellSuit_Teal": "Combinaison turquoise",
    "ShellSuit_Black": "Combinaison noire",
    "HazardSuit": "Combinaison hazmat (jaune fluo)",
    "Inmate": "Détenu (orange)",
    "Fireman": "Pompier",
    "Police": "Policier",
    "Doctor": "Médecin",
    "Nurse": "Infirmière",
    "PrisonGuard": "Gardien de prison",
    "StripperPink": "Strip-teaseuse, tenue rose",
    "StripperBlack": "Strip-teaseuse, tenue noire",
    "WaiterStripper": "Strip-tease en tenue de service",
    "StripperNaked": "Strip-teaseuse nue — déconseillé en stream",
    "Stripper": "Strip-teaseur",
    "CowboyStripper": "Strip-teaseur cow-boy",
    "PoliceStripper": "Strip-teaseur policier",
    "FiremanStripper": "Strip-teaseur pompier",
}
# Pour quel sexe une tenue existe : les deux listes du registre, `m_FemaleOutfits` et
# `m_MaleOutfits`. Un nom absent de la liste du sexe tiré laisse le zombie sans tenue.
SEX_FEMALE = "female"
SEX_MALE = "male"
SEX_BOTH = "both"
REGISTRY_LISTS = {"m_FemaleOutfits": SEX_FEMALE, "m_MaleOutfits": SEX_MALE}
REGISTRY_NAME = "m_Name"
ONLY_SUFFIX = {SEX_FEMALE: " — femmes seulement", SEX_MALE: " — hommes seulement"}
ONLY_TEXT = {SEX_FEMALE: "n'existe que pour les femmes", SEX_MALE: "n'existe que pour les hommes"}
# Réglage `zombie_sex` : le sixième argument d'`addZombiesInOutfit`, un pourcentage de femelles.
SEX_AUTO = "auto"
SEX_RANDOM = "random"
SEX_PERCENT = {SEX_FEMALE: 100, SEX_MALE: 0}
SEXES = {
    SEX_AUTO: "Selon l'uniforme",
    SEX_FEMALE: "Femmes",
    SEX_MALE: "Hommes",
    SEX_RANDOM: "Aléatoire (comme avant, même si l'uniforme n'existe que pour un sexe)",
}
# La clé du preset effectif, recopiée dans chaque commande de pop (`service/rules.py`).
OUTFIT_TABLE_KEY = "outfit"
# De même pour le sexe : un entier de 0 à 100, ou pas de clé quand le jeu tire le sexe.
SEX_TABLE_KEY = "sex"

WORLD_ONLY_NEW = "Ne compte qu'avec un monde neuf : un monde gardé a déjà sa date et sa population."

FIELDS: tuple[dict[str, Any], ...] = (
    _field("Zombies", "Population de base", GROUP_WORLD, "int", 1, 6, 5,
           help_="Écrit aussi les multiplicateurs de ZombieConfig, que lit le serveur dédié.",
           labels={1: "Hardcore", 2: "Très élevé", 3: "Élevé", 4: "Normal", 5: "Faible",
                   6: "Aucun"}),
    _field("ZombieLore.Sight", "Vision des zombies", GROUP_WORLD, "int", 1, 3, 2,
           labels={1: "Aiguisée", 2: "Normale", 3: "Pauvre"}),
    _field("ZombieLore.Hearing", "Ouïe des zombies", GROUP_WORLD, "int", 1, 3, 2,
           labels={1: "Précise", 2: "Normale", 3: "Pauvre"}),
    _field("ZombieLore.Strength", "Force des zombies", GROUP_WORLD, "int", 1, 4, 2,
           labels={1: "Hors norme", 2: "Normale", 3: "Faible", 4: "Aléatoire"}),
    _field("ZombieLore.Toughness", "Résistance des zombies", GROUP_WORLD, "int", 1, 4, 2,
           labels={1: "Résistants", 2: "Normaux", 3: "Fragiles", 4: "Aléatoire"}),
    _field("ZombieLore.Cognition", "Intelligence des zombies", GROUP_WORLD, "int", 1, 3, 3,
           labels={1: "Ouvrent les portes", 2: "Se déplacent", 3: "Déplacements basiques"}),
    _field("ZombieLore.Memory", "Mémoire des zombies", GROUP_WORLD, "int", 1, 4, 2,
           labels={1: "Longue", 2: "Normale", 3: "Courte", 4: "Aucune"}),
    _field("ZombieLore.Transmission", "Infection", GROUP_WORLD, "int", 1, 3, 1,
           labels={1: "Sang et salive", 2: "Salive uniquement", 3: "Tout le monde est infecté"}),
    _field("StartTime", "Heure de départ", GROUP_WORLD, "int", 1, 9, 2, help_=WORLD_ONLY_NEW,
           labels={index: f"{hour} h" for index, hour in START_HOURS.items()}),
    _field("StartMonth", "Mois de départ", GROUP_WORLD, "int", 1, 12, 7, help_=WORLD_ONLY_NEW,
           labels={index: name for index, name in enumerate(MONTHS, start=1)}),
    _field("DayLength", "Durée d'un jour de jeu", GROUP_WORLD, "int", 1, 7, 7,
           unit="réelles", labels={index: _day_label(index) for index in range(1, 8)}),
    _field("monde_neuf", "Monde neuf", GROUP_WORLD, "bool", None, None, True,
           help_="Efface les deux mondes et leurs snapshots avant le lancement : PZ les recrée."),
    _field("start_weapon", "Arme de départ", GROUP_RULES, "choice", None, None, NO_WEAPON,
           help_="Une arme aux pieds de chaque joueur dès son arrivée, une seule fois par duel.",
           labels={NO_WEAPON: "Aucune", **START_WEAPONS}),
    _field("count_vehicle_kills", "Compter les kills en véhicule", GROUP_RULES, "bool",
           None, None, False,
           help_="Par défaut, si le joueur est dans un véhicule à la mort du zombie, le kill "
                 "ne compte ni pour le score, ni pour les vagues, ni pour les combos. "
                 "Cochez pour inclure les écrasements et les tirs à bord."),
    _field("zombies_par_kill", "Zombies par kill", GROUP_RULES, "int", 1, 30, 10,
           unit="zombies", help_="Envoyés chez l'adversaire à chaque zombie tué."),
    _field("zombie_outfit", "Type de zombie envoyé", GROUP_RULES, "choice", None, None,
           OUTFIT_RANDOM,
           help_="L'uniforme des zombies envoyés. Aléatoire garde le tirage du jeu.",
           labels={OUTFIT_RANDOM: OUTFIT_RANDOM_LABEL}),
    _field("zombie_sex", "Sexe des zombies envoyés", GROUP_RULES, "choice", None, None, SEX_AUTO,
           help_="Un uniforme qui n'existe que pour un sexe impose ce sexe : sans lui, le "
                 "zombie naîtrait sans tenue.",
           labels=SEXES),
    _field("sprinter_percent", "Sprinters", GROUP_RULES, "int", 0, 100, 3, unit="%",
           help_="À 3 %, les 34e, 67e et 100e zombies envoyés à chaque camp sont des sprinters."),
    _field("pop_distance", "Distance des pops", GROUP_RULES, "range", 10, 100, [12, 20],
           unit="cases", help_="Minimum et maximum, le minimum strictement plus petit."),
    _field("aggro", "Agressivité des pops", GROUP_RULES, "float", 0, 1, 0.6,
           help_="Intensité de l’agressivité. À zéro, aucun ciblage forcé. Au-dessus, chaque zombie vise le joueur."),
    _field("spacing", "Espacement des pops", GROUP_RULES, "int", 0, 20, 4, unit="cases"),
    _field("warn_s", "Préavis", GROUP_RULES, "int", 0, 15, 6, unit="s"),
    _field("soin_sur_blessure", "Caisse de soin sur blessure", GROUP_RULES, "bool", None, None,
           True),
    _field("duration_s", "Durée du match", GROUP_RULES, "int", 300, 3600, 1500, unit="s"),
)
FIELD_BY_KEY = {field["key"]: field for field in FIELDS}
# Les réglages qui vont dans `SandboxVars` tels quels ; `DayLength` passe par `write_sandbox`.
SANDBOX_KEYS = tuple(
    field["key"]
    for field in FIELDS
    if field["group"] == GROUP_WORLD and field["key"] not in ("DayLength", "monde_neuf")
)
REPR_MAX = 40
# Tenues offertes → sexe pour lequel elles existent ; refait par `use_outfit_registry`.
OUTFIT_SEX: dict[str, str] = {}
# Dernière lecture du registre : `path`, `error`, `withdrawn`, `notice`. Même objet d'un bout à
# l'autre du processus, refait sur place par `use_outfit_registry`.
OUTFIT_REGISTRY: dict[str, Any] = {}
# Deux relectures ne s'entrelacent pas : le préflight et le choix du dossier viennent de l'API.
_OUTFIT_LOCK = threading.RLock()


class SettingsRefused(ValueError):
    """Un réglage refusé : le message nomme la clé, la borne et la valeur reçue."""


def _shown(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= REPR_MAX else text[: REPR_MAX - 1] + "…"


def _refuse(key: str, reason: str, value: Any) -> SettingsRefused:
    return SettingsRefused(f"réglage « {key} » refusé : {reason}, reçu {_shown(value)}")


def read_outfit_registry(path: str | os.PathLike[str]) -> dict[str, str]:
    """Lit le registre des tenues du jeu : nom → `female`, `male` ou `both`.

    Lève `OSError` ou `ValueError` : fichier absent, XML cassé, ou registre sans aucune tenue.
    """
    try:
        root = ElementTree.parse(path).getroot()
    except ElementTree.ParseError as exc:
        raise ValueError(f"XML illisible ({exc})") from exc
    found: dict[str, str] = {}
    for outfit in root:
        sex = REGISTRY_LISTS.get(outfit.tag)
        name = (outfit.findtext(REGISTRY_NAME) or "").strip()
        if sex is None or not name:
            continue
        found[name] = sex if found.get(name, sex) == sex else SEX_BOTH
    if not found:
        raise ValueError("aucune tenue dans le registre")
    return found


def use_outfit_registry(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Refait l'offre de `zombie_outfit` d'après le registre de `path`, sinon du jeu installé.

    Ne lève rien : un registre illisible réduit l'offre à `random`. Rend ce qui a été lu —
    `path`, `error` (ou `None`), `withdrawn` (les noms de la sélection absents du registre) et
    `notice`, le texte que le champ porte pour le lobby, vide quand il n'y a rien à signaler.
    """
    registry: dict[str, str] = {}
    error = None
    try:
        path = paths.clothing_registry() if path is None else path
        if path is None:
            raise FileNotFoundError("aucun dossier du jeu où chercher")
        registry = read_outfit_registry(path)
    except (OSError, ValueError, RuntimeError) as exc:
        error = str(exc) or type(exc).__name__
    offered = {name: registry[name] for name in OUTFIT_SELECTION if name in registry}
    withdrawn = [] if error else [name for name in OUTFIT_SELECTION if name not in registry]
    labels = {OUTFIT_RANDOM: OUTFIT_RANDOM_LABEL}
    for name, sex in offered.items():
        labels[name] = OUTFIT_SELECTION[name] + ONLY_SUFFIX.get(sex, "")
    if error:
        notice = (
            "Registre des tenues du jeu illisible : seul le tirage aléatoire est proposé "
            f"({path if path is not None else 'media/clothing/clothing.xml'} : {error})."
        )
    elif withdrawn:
        notice = (
            f"Uniformes retirés de l'offre, absents du registre du jeu : {', '.join(withdrawn)}."
        )
    else:
        notice = ""
    report = {
        "path": None if path is None else str(path),
        "error": error,
        "withdrawn": withdrawn,
        "notice": notice,
    }
    field = FIELD_BY_KEY["zombie_outfit"]
    with _OUTFIT_LOCK:
        field["choices"] = _choices(labels)
        field["defaut"] = OUTFIT_DEFAULT if OUTFIT_DEFAULT in offered else OUTFIT_RANDOM
        if notice:
            field["notice"] = notice
        else:
            field.pop("notice", None)
        # Un même avis ne se réécrit pas au journal à chaque relecture du même registre.
        if notice and notice != OUTFIT_REGISTRY.get("notice"):
            LOGGER.warning("%s", notice)
        OUTFIT_SEX.clear()
        OUTFIT_SEX.update(offered)
        OUTFIT_REGISTRY.clear()
        OUTFIT_REGISTRY.update(report)
    return dict(report)


def _same_file(left: str | os.PathLike[str] | None, right: str | os.PathLike[str]) -> bool:
    if left is None:
        return False
    return os.path.normcase(os.path.realpath(left)) == os.path.normcase(os.path.realpath(right))


def follow_game_dir(game_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """Relit le registre dans `game_dir`, le dossier du jeu que le préflight vient d'accepter.

    Le registre lu à l'import ne connaît que `--pz-dir`, `PZ_INSTALL_DIR` et le Steam par défaut ;
    le dossier choisi dans le lobby, le registre Windows et une bibliothèque Steam secondaire
    arrivent par ici. Rien n'est relu quand ce registre est déjà celui en place et qu'il a été
    lu sans erreur ; après une erreur, chaque appel réessaie. Ne lève rien, rend la lecture.
    """
    path = paths.game_clothing_registry(game_dir)
    with _OUTFIT_LOCK:
        if OUTFIT_REGISTRY.get("error") is None and _same_file(OUTFIT_REGISTRY.get("path"), path):
            return dict(OUTFIT_REGISTRY)
        return use_outfit_registry(path)


def outfit_notice() -> str:
    """L'avis de la dernière lecture du registre, vide quand il n'y a rien à signaler."""
    return OUTFIT_REGISTRY.get("notice") or ""




# Au démarrage : le registre du jeu installé. Le moteur suit ensuite le dossier que le préflight
# retient (`follow_game_dir`) ; un test ou un outil relit par `use_outfit_registry`.
use_outfit_registry()


def outfit_sex(outfit: str, sex: str) -> int | None:
    """Le pourcentage de femelles à demander au jeu, ou `None` pour lui laisser le tirage.

    `auto` suit l'uniforme : 100 s'il n'existe que pour les femmes, 0 que pour les hommes, rien
    sinon. `female` et `male` s'imposent, sauf à un uniforme de l'autre sexe seul : refus, qui
    nomme l'uniforme. `random` ne demande rien, comme avant P9F25.
    """
    only = OUTFIT_SEX.get(outfit, SEX_BOTH)
    if sex == SEX_RANDOM:
        return None
    if sex == SEX_AUTO:
        return SEX_PERCENT.get(only)
    if only not in (SEX_BOTH, sex):
        raise _refuse("zombie_sex", f"l'uniforme « {outfit} » {ONLY_TEXT[only]}", sex)
    return SEX_PERCENT[sex]


def _kill_effect(table: Mapping[str, Any]) -> Mapping[str, Any] | None:
    for rule in table.get("rules", []):
        if rule.get("id") == KILL_RULE:
            for effect in rule["effects"]:
                if effect.get("kind") == POP_KIND:
                    return effect
    return None


def _preset_field(field: dict, preset: Mapping[str, Any] | None) -> dict:
    if field["key"] == "duration_s" and preset and preset.get("id") == "demo":
        return {**field, "min": 90}
    return field


def _clamped(field: Mapping[str, Any], value: Any) -> Any:
    """Ramène dans les bornes un défaut lu dans un preset : jamais une valeur reçue."""
    if field["type"] == "range":
        low, high = (max(field["min"], min(field["max"], part)) for part in value)
        return [low, high] if low < high else list(field["defaut"])
    return max(field["min"], min(field["max"], value))


def defaults(preset: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Les défauts du catalogue ; ceux des règles se lisent dans `preset` quand il les porte.

    Pour `duel_rapide`, les deux coïncident : c'est le preset dont le catalogue est tiré.
    """
    values = {field["key"]: copy.deepcopy(field["defaut"]) for field in FIELDS}
    if preset is None:
        return values
    found: dict[str, Any] = {"duration_s": preset.get("duration_s"),
                             "DayLength": preset.get("day_length")}
    for key in ("start_weapon", "count_vehicle_kills", "sprinter_percent", "aggro", "spacing"):
        found[key] = preset.get(key)
    # Sans la clé, le cœur ne compte aucun sprinter : le défaut honnête est zéro.
    found["sprinter_percent"] = preset.get("sprinter_percent", 0)
    effect = _kill_effect(preset)
    if effect is not None:
        found["zombies_par_kill"] = effect.get("n")
        found["pop_distance"] = effect.get("distance")
        found["warn_s"] = effect.get("warn_s")
    # Sans la clé, on garde le défaut disponible dans le registre du jeu.
    found["zombie_outfit"] = preset.get(OUTFIT_TABLE_KEY)
    found["soin_sur_blessure"] = any(rule.get("id") == CARE_RULE for rule in preset["rules"])
    for key, value in found.items():
        if value is None:
            continue
        field = _preset_field(FIELD_BY_KEY[key], preset)
        if field["type"] in ("int", "float", "range") and "choices" not in field:
            value = _clamped(field, value)
        elif "choices" in field and value not in {c["value"] for c in field["choices"]}:
            continue
        values[key] = copy.deepcopy(value)
    return values


def catalog(preset: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """Le catalogue servi à la page, dans l'ordre d'affichage, défauts de `preset` compris."""
    values = defaults(preset)
    fields = [
        {**copy.deepcopy(_preset_field(field, preset)), "defaut": values[field["key"]]}
        for field in FIELDS
    ]
    for field in fields:
        if field["key"] == "monde_neuf":
            field["preserve"] = True
    return fields


def _number(key: str, value: Any, integer: bool) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        kind = "entier" if integer else "nombre"
        raise _refuse(key, f"{kind} attendu", value)
    if integer and not isinstance(value, int):
        raise _refuse(key, "entier attendu", value)
    # Un entier Python n'a pas de borne : il ne passe jamais par `float`, qui déborderait
    # (OverflowError) sur quelques centaines de chiffres. Les bornes du champ le refuseront.
    if isinstance(value, float) and not math.isfinite(value):
        raise _refuse(key, "nombre fini attendu", value)
    return value


def _bounded(field: Mapping[str, Any], value: int | float, raw: Any) -> None:
    key = field["key"]
    if value < field["min"]:
        raise _refuse(key, f"borne min {field['min']}", raw)
    if value > field["max"]:
        raise _refuse(key, f"borne max {field['max']}", raw)


def _check(field: Mapping[str, Any], value: Any) -> Any:
    key, kind = field["key"], field["type"]
    if kind == "bool":
        if not isinstance(value, bool):
            raise _refuse(key, "vrai ou faux attendu", value)
        return value
    if kind == "range":
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise _refuse(key, "deux entiers [min, max] attendus", value)
        low, high = (_number(key, part, True) for part in value)
        for part in (low, high):
            _bounded(field, part, value)
        if low >= high:
            raise _refuse(key, "minimum strictement inférieur au maximum attendu", value)
        return [low, high]
    if kind == "choice":
        # Égalité stricte sur des chaînes : `"police"` n'est pas `"Police"`, et rien n'est deviné.
        accepted = [choice["value"] for choice in field["choices"]]
        if not isinstance(value, str) or value not in accepted:
            raise _refuse(key, f"une valeur parmi {', '.join(accepted)} attendue", value)
        return value
    number = _number(key, value, kind == "int")
    _bounded(field, number, value)
    if "choices" in field and number not in {choice["value"] for choice in field["choices"]}:
        raise _refuse(key, "valeur hors des choix proposés", value)
    return number


def validate(raw: Any, preset: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Rend les réglages complets : ceux de `raw`, contrôlés, sur les défauts de `preset`.

    Tout se refuse, rien ne s'écrête : une clé inconnue, un type faux, une valeur hors bornes.
    """
    if not isinstance(raw, Mapping):
        raise SettingsRefused(f"réglages refusés : objet attendu, reçu {_shown(raw)}")
    values = defaults(preset)
    for key, value in raw.items():
        field = FIELD_BY_KEY.get(key) if isinstance(key, str) else None
        if field is None:
            raise SettingsRefused(f"réglage inconnu « {_shown(key)[1:-1]} » refusé")
        values[key] = _check(_preset_field(field, preset), value)
    # Un duo incohérent se refuse ici, au réglage : il donnerait des zombies sans tenue.
    outfit_sex(values["zombie_outfit"], values["zombie_sex"])
    return values


def sandbox_values(settings: Mapping[str, Any]) -> dict[str, Any]:
    """Ce que les réglages écrivent dans `SandboxVars`, hors `DayLength`, verrous compris."""
    values = {key: settings[key] for key in SANDBOX_KEYS}
    values.update(zip(POPULATION_KEYS, POPULATION[settings["Zombies"]]))
    values.update(LOCKED_SANDBOX)
    return values


def _vehicle_kill_summary(settings: Mapping[str, Any]) -> str:
    return "Kills en véhicule comptés" if settings["count_vehicle_kills"] else "Kills en véhicule exclus"


def _summary_lines(table: Mapping[str, Any], settings: Mapping[str, Any]) -> list[str]:
    low, high = settings["pop_distance"]
    pct = settings["sprinter_percent"]
    lines = [
        f"1 zombie tué → {settings['zombies_par_kill']} zombies chez l'adversaire, à "
        f"{low}–{high} cases, annoncés {settings['warn_s']} s avant",
        _vehicle_kill_summary(settings),
    ]
    if "start_weapon" in table:
        lines.append(f"Arme de départ au sol pour chaque joueur · {START_WEAPONS[table['start_weapon']]}")
    if pct:
        lines.append(
            f"{pct} % des zombies envoyés sont des rôdeurs rapides, à la place d'un zombie, "
            "jamais en plus"
        )
    if settings["zombie_outfit"] != OUTFIT_RANDOM:
        outfit = _choice_label("zombie_outfit", settings["zombie_outfit"])
        lines.append(f"Les zombies envoyés portent l'uniforme : {outfit}")
    sex = _sex_of(settings)
    if sex is not None:
        lines.append(f"Les zombies envoyés sont tous des {SEX_WORDS[sex]}")
    if settings["soin_sur_blessure"]:
        lines.append("1 blessure reçue → caisse de soin à proximité")
    others = [rule["id"] for rule in table["rules"] if rule["id"] not in (KILL_RULE, CARE_RULE)]
    if others:
        lines.append(f"Autres règles du preset : {', '.join(others)}")
    return lines


def effective_table(preset: Mapping[str, Any], settings: Mapping[str, Any]) -> dict[str, Any]:
    """Le preset joué, construit en mémoire sur une copie : le fichier ne change jamais.

    Un preset sans règle `kill_baseline` ne peut pas recevoir les réglages de pop : refus.
    """
    table = copy.deepcopy(dict(preset))
    effect = _kill_effect(table)
    if effect is None:
        raise SettingsRefused(
            f"réglages refusés : le preset {table.get('id')} n'a pas de règle {KILL_RULE} à régler"
        )
    effect["n"] = settings["zombies_par_kill"]
    effect["distance"] = list(settings["pop_distance"])
    effect["warn_s"] = settings["warn_s"]
    for key in ("count_vehicle_kills", "sprinter_percent", "aggro", "spacing", "duration_s"):
        table[key] = settings[key]
    table["day_length"] = settings["DayLength"]
    if settings.get("start_weapon", NO_WEAPON) == NO_WEAPON:
        table.pop("start_weapon", None)
    else:
        table["start_weapon"] = settings["start_weapon"]
    # Inscrire la tenue dans les effets de horde préserve les anciens journaux sans tenue.
    hordes = [effect for rule in table["rules"] for effect in rule["effects"]
              if effect["kind"] == "horde_area"]
    sex = _sex_of(settings)
    for target in [table, *hordes]:
        target[OUTFIT_TABLE_KEY] = settings["zombie_outfit"]
        target.pop(SEX_TABLE_KEY, None)
        if sex is not None:
            target[SEX_TABLE_KEY] = sex
    has_care = any(rule["id"] == CARE_RULE for rule in table["rules"])
    if settings["soin_sur_blessure"] and not has_care:
        table["rules"].append(copy.deepcopy(CARE_RULE_BODY))
        if CARE_ATOM not in table["atoms"]:
            table["atoms"].append(CARE_ATOM)
    elif not settings["soin_sur_blessure"] and has_care:
        table["rules"] = [rule for rule in table["rules"] if rule["id"] != CARE_RULE]
    table["summary"] = _summary_lines(table, settings)
    return table


SEX_WORDS = {100: "femmes", 0: "hommes"}


def _sex_of(settings: Mapping[str, Any]) -> int | None:
    """Le sexe à écrire pour ces réglages. Sans `zombie_sex` (réglages d'avant P9F25), rien."""
    if "zombie_sex" not in settings:
        return None
    return outfit_sex(settings["zombie_outfit"], settings["zombie_sex"])


def _choice_label(key: str, value: Any) -> str:
    for choice in FIELD_BY_KEY[key].get("choices", []):
        if choice["value"] == value:
            return choice["label"]
    return str(value)


def _minutes(seconds: int) -> str:
    minutes, rest = divmod(seconds, 60)
    return f"{minutes} min {rest:02d}" if rest else f"{minutes} min"


def summary(settings: Mapping[str, Any]) -> str:
    """Une ligne lisible, en français, de ce qui se jouera."""
    low, high = settings["pop_distance"]
    parts = [
        f"{_choice_label('Zombies', settings['Zombies'])} ({settings['Zombies']})",
        f"vision {settings['ZombieLore.Sight']}",
        f"ouïe {settings['ZombieLore.Hearing']}",
        f"zombies {_choice_label('ZombieLore.Toughness', settings['ZombieLore.Toughness']).lower()}",
        f"{settings['zombies_par_kill']} z par kill",
        _vehicle_kill_summary(settings),
        f"{settings['sprinter_percent']} % sprinter",
        f"pops à {low}–{high} cases",
        *(
            [f"uniforme : {_choice_label('zombie_outfit', settings['zombie_outfit'])}"]
            if settings["zombie_outfit"] != OUTFIT_RANDOM
            else []
        ),
        *([f"zombies : {SEX_WORDS[sex]}"] if (sex := _sex_of(settings)) is not None else []),
        "monde neuf" if settings["monde_neuf"] else "monde gardé",
        _minutes(settings["duration_s"]),
    ]
    if settings.get("start_weapon", NO_WEAPON) != NO_WEAPON:
        parts.append(f"arme de départ · {START_WEAPONS[settings['start_weapon']]}")
    return " · ".join(parts)
