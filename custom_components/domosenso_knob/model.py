"""The model of the knob protocol v1: which areas the carousel shows and what each offers.

Pure Python: nothing here imports Home Assistant. The integration's adapter (a later task) fills a
`Snapshot` from Home Assistant's registries and states, then calls `build_model`.

The choice rules are ported from Pocket (catalog, components/pocket/cards/lib/): each function
names the JavaScript function it mirrors, and tests/test_pocket_parity.py holds Pocket's own cases.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .const import (
    HOME_ID, MAX_ACTIONS, MAX_CAROUSEL, MAX_LABEL, MAX_MODEL_BYTES, MAX_SCENES, MAX_SOURCES,
    MODEL_WARN_BYTES, PROTOCOL_VERSION, STRINGS)

_LOGGER = logging.getLogger(__name__)

# media.js GONE: a found player in one of these states is left out.
GONE = frozenset({"unavailable", "unknown"})
# media.js FEATURES.select_source (MediaPlayerEntityFeature.SELECT_SOURCE).
SELECT_SOURCE = 2048


@dataclass(frozen=True)
class Area:
    id: str
    name: str


@dataclass(frozen=True)
class EntityState:
    state: str
    attributes: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Snapshot:
    """What the model is built from.

    areas: Home Assistant's areas, in its order.
    entities_by_area: area id -> the shown entities placed in it (their own area, else their
        device's; hidden, disabled and diagnostic ones already left out), in registry order.
    states: entity id -> state.
    rooms: the home inputs' `rooms` (id, name {lang: str}, area?, lights, scenes, climate, air,
        media). `lights`, `scenes` and `media` are an entity id, a list of them, or a list of
        `{entity, name?}`. A room's `area` places it on a Home Assistant area (else its id does).
    store: Pocket's home store (home-store.js) or None.
    """

    areas: tuple[Area, ...] = ()
    entities_by_area: Mapping[str, Sequence[str]] = field(default_factory=dict)
    states: Mapping[str, EntityState] = field(default_factory=dict)
    rooms: tuple[Mapping[str, Any], ...] = ()
    store: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class QuickAction:
    entity_id: str
    label: str
    icon: str | None = None
    confirm: bool = False
    area: str | None = None


@dataclass(frozen=True)
class KnobSettings:
    dim_after_s: int = 20
    dim_level: int = 10
    active_level: int = 40
    start_view: str = "last"
    volume_step: int = 1
    brightness_step: int = 5
    actions: tuple[QuickAction, ...] = ()


def snapshot_from_dict(raw: Mapping[str, Any]) -> Snapshot:
    """A Snapshot from plain data (tests, fixtures)."""
    return Snapshot(
        areas=tuple(Area(a["id"], a["name"]) for a in raw.get("areas", [])),
        entities_by_area={k: tuple(v) for k, v in raw.get("entities_by_area", {}).items()},
        states={k: EntityState(v["state"], v.get("attributes", {})) for k, v in raw.get("states", {}).items()},
        rooms=tuple(raw.get("rooms", [])),
        store=raw.get("store"),
    )


# --- the choice rules ---------------------------------------------------------------------------


def _as_list(value: Any) -> list[str]:
    """`[x].flat()` of the JS: a string or a list of strings; an item may also be
    `{entity, name?}` (page-kit.js: `typeof l === "string" ? l : l?.entity`)."""
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else [value]
    ids = [i.get("entity") if isinstance(i, Mapping) else i for i in items]
    return [i for i in ids if isinstance(i, str) and i]


def _defaults_by_area(snapshot: Snapshot) -> dict[str, Mapping[str, Any]]:
    """Mirrors home-model.js defaultsByArea: a room's defaults by its `area`, else its id."""
    out: dict[str, Mapping[str, Any]] = {}
    for room in snapshot.rooms:
        area = room.get("area") or room.get("id")
        if area:
            out[area] = room
    return out


def ordered_area_ids(snapshot: Snapshot) -> list[str]:
    """The areas in the order the carousel takes them: the home inputs' rooms, then Home
    Assistant's others.

    Mirrors home-model.js orderedAreas for what it decides: a room with no Home Assistant area is
    not an area, and without any Home Assistant areas the inputs' rooms stand in. Pocket orders
    by floor; the knob follows the rooms' order, which the owner wrote.
    """
    rooms = [r["area"] if r.get("area") else r["id"] for r in snapshot.rooms if r.get("id")]
    if not snapshot.areas:
        return list(dict.fromkeys(r["id"] for r in snapshot.rooms if r.get("id")))
    known = [a.id for a in snapshot.areas]
    first = [r for r in dict.fromkeys(rooms) if r in known]
    return first + [a for a in known if a not in first]


def _players(snapshot: Snapshot) -> list[tuple[str, str]]:
    """Mirrors media.js playersOf: [(player id, area id)] — every area's named player, in the
    rooms' order, then the players Home Assistant places in an area, once each. A found player
    that is unavailable or unknown is left out; a named one stays (unless its entity is gone from
    Home Assistant altogether)."""
    seen: set[str] = set()
    players: list[tuple[str, str]] = []
    for room in snapshot.rooms:
        area = room.get("area") or room.get("id")
        for pid in _as_list(room.get("media")):
            if pid in seen or pid not in snapshot.states:
                continue
            seen.add(pid)
            players.append((pid, area))
    for area in ordered_area_ids(snapshot):
        for pid in snapshot.entities_by_area.get(area, ()):
            state = snapshot.states.get(pid)
            if not pid.startswith("media_player.") or pid in seen or state is None or state.state in GONE:
                continue
            seen.add(pid)
            players.append((pid, area))
    return players


def chosen_player(snapshot: Snapshot, area_id: str) -> str | None:
    """The area's media player: the first of playersOf in that area (the inputs' named one first)."""
    return next((pid for pid, area in _players(snapshot) if area == area_id), None)


def _without_members(snapshot: Snapshot, lights: list[str]) -> list[str]:
    """Mirrors home-model.js withoutMembers: a light group stands for its members."""
    members: set[str] = set()
    for lid in lights:
        listed = snapshot.states[lid].attributes.get("entity_id")
        if isinstance(listed, list):
            members.update(m for m in listed if m != lid)
    return [lid for lid in lights if lid not in members]


def _lights(snapshot: Snapshot, area_id: str) -> list[str]:
    """Mirrors home-model.js (`given?.lights ?? withoutMembers(inArea(hass, "light", id))`)."""
    given = _defaults_by_area(snapshot).get(area_id, {})
    if given.get("lights") is not None:
        lights = _as_list(given["lights"])
    else:
        lights = [e for e in snapshot.entities_by_area.get(area_id, ()) if e.startswith("light.")]
        lights = _without_members(snapshot, [e for e in lights if e in snapshot.states])
    # An entity Home Assistant no longer has is not a light to drive.
    return [lid for lid in lights if lid in snapshot.states]


def _is_hue_room(state: EntityState) -> bool:
    attrs = state.attributes
    return bool(attrs.get("is_hue_group")) and attrs.get("hue_type") == "room"


def chosen_light(snapshot: Snapshot, area_id: str) -> str | None:
    """The area's light: its Hue room group, else its first light. The Hue rule is the knob's own
    (Pocket lists every light); the list it chooses from is Pocket's."""
    lights = _lights(snapshot, area_id)
    return next((lid for lid in lights if _is_hue_room(snapshot.states[lid])), lights[0] if lights else None)


def _scenes(snapshot: Snapshot, area_id: str) -> list[str]:
    """Mirrors home-model.js (`given?.scenes ?? inArea(hass, "scene", id)`)."""
    given = _defaults_by_area(snapshot).get(area_id, {})
    if given.get("scenes") is not None:
        scenes = _as_list(given["scenes"])
    else:
        scenes = [e for e in snapshot.entities_by_area.get(area_id, ()) if e.startswith("scene.")]
    return [s for s in scenes if s in snapshot.states]


def sources_of(state: EntityState) -> list[str]:
    """Mirrors source-sheet.js sourcesOf: the source_list of a player that can select one and
    lists more than one."""
    try:
        bits = int(state.attributes.get("supported_features"))
    except (TypeError, ValueError):
        return []
    listed = state.attributes.get("source_list")
    if not bits & SELECT_SOURCE or not isinstance(listed, list):
        return []
    sources = [s for s in listed if isinstance(s, str) and s]
    return sources if len(sources) > 1 else []


def area_scenes(snapshot: Snapshot, area_id: str) -> list[str]:
    """The area's scenes in the default order (the inputs' list, else Home Assistant's)."""
    return _scenes(snapshot, area_id)


def area_name(snapshot: Snapshot, area_id: str, lang: str) -> str:
    return _area_name(snapshot, area_id, lang)


def _pocket_hides(snapshot: Snapshot, area_id: str) -> bool:
    """Pocket's "Not assigned" (home-store.js TYPES: "none") hides an area from its views."""
    area = ((snapshot.store or {}).get("areas") or {}).get(area_id) or {}
    return area.get("type") == "none"


def _area_name(snapshot: Snapshot, area_id: str, lang: str) -> str:
    """Mirrors home-model.js: `haArea.name || given.name || id`; a room's name is {lang: str}."""
    for area in snapshot.areas:
        if area.id == area_id and area.name:
            return area.name
    name = _defaults_by_area(snapshot).get(area_id, {}).get("name")
    if isinstance(name, Mapping):
        name = name.get(lang) or name.get("en") or next(iter(name.values()), None)
    return name or area_id


# --- limits -------------------------------------------------------------------------------------


class _Cuts:
    """Collects what the firmware limits cut, and logs it once."""

    def __init__(self) -> None:
        self.notes: list[str] = []

    def label(self, text: str) -> str:
        if len(text) > MAX_LABEL:
            self.notes.append(f"label {text[:MAX_LABEL]!r}… cut to {MAX_LABEL} characters")
            return text[:MAX_LABEL]
        return text

    def items(self, what: str, items: list, limit: int) -> list:
        if len(items) > limit:
            self.notes.append(f"{what}: {len(items)} cut to {limit}")
            return items[:limit]
        return items

    def log(self, logged: set[str] | None = None) -> None:
        """Warn about each cut; with `logged` (the caller's memory, updated in place) only about
        the cuts not logged by the build before, so a cut warns once until it changes."""
        for note in self.notes:
            if logged is None or note not in logged:
                _LOGGER.warning("Knob firmware limit: %s", note)
        if logged is not None:
            logged.clear()
            logged.update(self.notes)


# --- the model ----------------------------------------------------------------------------------


def build_model(snapshot: Snapshot, settings: KnobSettings, lang: str, *,
                logged_cuts: set[str] | None = None) -> dict:
    """The `model` variable of knob_set_model, as a dict (the caller JSON-encodes it).

    `logged_cuts`: a set the caller keeps between builds; the firmware-limit warnings then name
    each cut once until it changes. Without it every build warns.
    """
    cuts = _Cuts()
    strings = STRINGS.get(lang, STRINGS["en"])

    entries: list[dict] = []
    media: dict[str, dict] = {}
    light: dict[str, dict] = {}
    for area_id in ordered_area_ids(snapshot):
        if _pocket_hides(snapshot, area_id):
            continue
        views = []
        player = chosen_player(snapshot, area_id)
        lamp = chosen_light(snapshot, area_id)
        if player:
            views.append("media")
            # Source names travel whole: select_source needs the exact name. The knob cuts them
            # for display only (knob_ui.cpp render_picker_).
            sources = sources_of(snapshot.states[player])
            media[area_id] = {"entity": player, "sources": cuts.items(f"sources of {player}", sources, MAX_SOURCES)}
        if lamp:
            views.append("light")
            scenes = [{"id": sid, "label": cuts.label(snapshot.states[sid].attributes.get("friendly_name") or sid)}
                      for sid in _scenes(snapshot, area_id)]
            light[area_id] = {"entity": lamp, "scenes": cuts.items(f"scenes of {lamp}", scenes, MAX_SCENES)}
        if views:
            entries.append({"id": area_id, "label": cuts.label(_area_name(snapshot, area_id, lang)), "views": views})

    # The overview takes one slot of the carousel.
    entries = cuts.items("carousel", entries, MAX_CAROUSEL - 1)
    kept = {e["id"] for e in entries}
    media = {k: v for k, v in media.items() if k in kept}
    light = {k: v for k, v in light.items() if k in kept}

    actions: dict[str, list[dict]] = {HOME_ID: [], **{e["id"]: [] for e in entries}}
    for action in settings.actions:
        key = action.area or HOME_ID
        if action.entity_id not in snapshot.states or key not in actions:
            # The entity is gone (renamed, deleted), or its area: no dead button.
            continue
        actions[key].append({"id": action.entity_id, "label": cuts.label(action.label), "icon": action.icon,
                             "confirm": action.confirm})
    actions = {k: cuts.items(f"actions of {k}", v, MAX_ACTIONS) for k, v in actions.items()}

    model = {
        "v": PROTOCOL_VERSION,
        "lang": lang,
        "strings": dict(strings),
        "carousel": [{"id": HOME_ID, "label": cuts.label(strings["apartment"])}, *entries],
        "media": media,
        "light": light,
        "actions": actions,
    }
    fit_model(model, cuts)
    cuts.log(logged_cuts)
    return model


def model_bytes(model: Mapping[str, Any]) -> int:
    """The model's length as the knob receives it: the JSON text the coordinator sends (compact,
    UTF-8, not ASCII-escaped)."""
    return len(json.dumps(model, ensure_ascii=False, separators=(",", ":")).encode())


def fit_model(model: dict, cuts: _Cuts) -> None:
    """Keep the model within the knob's MAX_MODEL_BYTES, which refuses a larger one: cut the last
    scene of the area with the most scenes, then the last source of the area with the most sources,
    until it fits. Each area's cut is noted once; above MODEL_WARN_BYTES a note says so."""
    size = model_bytes(model)
    before: dict[tuple[str, str], int] = {}
    for section, key in (("light", "scenes"), ("media", "sources")):
        while size > MAX_MODEL_BYTES:
            lists = [(len(entry[key]), area) for area, entry in model[section].items() if entry[key]]
            if not lists:
                break
            _, area = max(lists)
            before.setdefault((key, area), len(model[section][area][key]))
            model[section][area][key].pop()
            size = model_bytes(model)
    for (key, area), count in before.items():
        section = "light" if key == "scenes" else "media"
        cuts.notes.append(f"{key} of {model[section][area]['entity']}: {count} cut to "
                          f"{len(model[section][area][key])} to fit the model in {MAX_MODEL_BYTES} bytes")
    if size > MAX_MODEL_BYTES:
        cuts.notes.append(f"model still above {MAX_MODEL_BYTES} bytes after cutting scenes and sources: "
                          "the knob refuses it and keeps its previous model")
    elif size > MODEL_WARN_BYTES:
        cuts.notes.append(f"model above {MODEL_WARN_BYTES} bytes, near the knob's limit of {MAX_MODEL_BYTES}")
