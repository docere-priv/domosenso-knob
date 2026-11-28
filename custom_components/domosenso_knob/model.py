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
    CLIMATE_DEVICE_CLASSES, CLIMATE_READINGS, HOME_ID, MAX_ACTIONS, MAX_CAROUSEL, MAX_CLIMATE_ROOMS, MAX_LABEL,
    MAX_LIGHT_ROOMS, MAX_MODEL_BYTES, MAX_SCENES, MAX_SOURCES, MODEL_WARN_BYTES, PROTOCOL_VERSION, STRINGS, VIEWS)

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
    settings: the knob's per-room settings (store.py's data, gone entities already back to their
        defaults: store.resolve) or None for all defaults.
    """

    areas: tuple[Area, ...] = ()
    entities_by_area: Mapping[str, Sequence[str]] = field(default_factory=dict)
    states: Mapping[str, EntityState] = field(default_factory=dict)
    rooms: tuple[Mapping[str, Any], ...] = ()
    store: Mapping[str, Any] | None = None
    settings: Mapping[str, Any] | None = None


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
    off_after_s: int = 60
    wifi_off_after_min: int = 60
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
        settings=raw.get("settings"),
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


# --- the knob's per-room settings ---------------------------------------------------------------

# store.py AREA_DEFAULTS, repeated here so the core stays free of Home Assistant.
_AREA_DEFAULTS: Mapping[str, Any] = {"visible": True, "position": 0, "views": list(VIEWS), "media_player": None,
                                     "scenes": None, "actions": []}


def knob_area(snapshot: Snapshot, area_id: str) -> Mapping[str, Any]:
    """The area's knob settings, its defaults where it has none."""
    given = ((snapshot.settings or {}).get("areas") or {}).get(area_id) or {}
    return {**_AREA_DEFAULTS, **given}


def is_hidden(snapshot: Snapshot, area_id: str) -> bool:
    """Left out everywhere: Pocket's "Not assigned", or the knob's settings (not visible, or no
    views at all)."""
    area = knob_area(snapshot, area_id)
    return _pocket_hides(snapshot, area_id) or not area["visible"] or not area["views"]


def is_outside(snapshot: Snapshot, area_id: str) -> bool:
    """Pocket's area type "outside" (home-store.js TYPES)."""
    area = ((snapshot.store or {}).get("areas") or {}).get(area_id) or {}
    return area.get("type") == "outside"


def visible_area_ids(snapshot: Snapshot) -> list[str]:
    """The areas the knob shows, by their `position` setting, then in ordered_area_ids's order."""
    order = [a for a in ordered_area_ids(snapshot) if not is_hidden(snapshot, a)]
    index = {a: i for i, a in enumerate(order)}
    return sorted(order, key=lambda a: (knob_area(snapshot, a)["position"], index[a]))


def area_player(snapshot: Snapshot, area_id: str) -> str | None:
    """The area's player: the settings' override while Home Assistant has it available, else
    chosen_player (Review Focus 2: a gone or unavailable override falls back)."""
    override = knob_area(snapshot, area_id)["media_player"]
    state = snapshot.states.get(override) if isinstance(override, str) else None
    if state is not None and state.state not in GONE:
        return override
    return chosen_player(snapshot, area_id)


def area_scene_ids(snapshot: Snapshot, area_id: str) -> list[str]:
    """The area's scenes on the knob: the favourites in their order (those Home Assistant has),
    else all of them (area_scenes)."""
    favourites = knob_area(snapshot, area_id)["scenes"]
    # An empty list is the default too (store._scenes keeps it as None).
    if isinstance(favourites, list) and favourites:
        return [s for s in favourites if s in snapshot.states]
    return area_scenes(snapshot, area_id)


def climate_sensors(snapshot: Snapshot, area_id: str) -> dict[str, str]:
    """The area's Climate & air readings, values key -> sensor: the home inputs' room's `climate` and
    `air` sensors, then the area's own sensors by device class for the keys still missing. Only
    sensors Home Assistant has. One definition for model.climate_rooms, the climate view's values and
    the settings card's `has.climate`."""
    room = _defaults_by_area(snapshot).get(area_id, {})
    found: dict[str, str] = {}
    for key, (section, name) in CLIMATE_READINGS.items():
        entity = (room.get(section) or {}).get(name) if isinstance(room.get(section), Mapping) else None
        if isinstance(entity, str) and entity in snapshot.states:
            found[key] = entity
    for entity in snapshot.entities_by_area.get(area_id, ()):
        state = snapshot.states.get(entity)
        key = CLIMATE_DEVICE_CLASSES.get(state.attributes.get("device_class")) if state else None
        if entity.startswith("sensor.") and key and key not in found:
            found[key] = entity
    return {key: found[key] for key in CLIMATE_READINGS if key in found}


def comfort_room(snapshot: Snapshot, area_id: str) -> str:
    """The room id climate-air names the area's comfort helpers by: `outside` for an outside area,
    else the home inputs' room on the area, else the area id."""
    if is_outside(snapshot, area_id):
        return "outside"
    room = _defaults_by_area(snapshot).get(area_id)
    return room["id"] if room and room.get("id") else area_id


def resolve_media_area(model: Mapping[str, Any], states: Mapping[str, EntityState], last: str | None) -> str | None:
    """The area the Media mode (`_media`) stands for, sticky: `last` (the one the knob shows or
    used last) while it plays, else the first whose player plays, else `last`, else the first with
    media; None without any. In carousel order, then the model's other media areas. A second player
    starting does not take the view from one that still plays."""
    media = model.get("media", {})
    order = [e["id"] for e in model.get("carousel", ()) if e["id"] in media]
    order += [a for a in media if a not in order]

    def playing(area: str) -> bool:
        state = states.get(media[area]["entity"])
        return state is not None and state.state == "playing"

    if last in media and playing(last):
        return last
    for area in order:
        if playing(area):
            return area
    if last in media:
        return last
    return order[0] if order else None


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
    climate_rooms: list[dict] = []
    light_rooms: list[str] = []
    for area_id in visible_area_ids(snapshot):
        allowed = knob_area(snapshot, area_id)["views"]
        label = cuts.label(_area_name(snapshot, area_id, lang))
        # The area's `views` setting governs its room views and the modes alike: a room without
        # `media` is not in the Media mode, without `light` not in Lights, without `climate` not in
        # the Climate & air lens.
        views: list[str] = []
        player = area_player(snapshot, area_id) if "media" in allowed else None
        lamp = chosen_light(snapshot, area_id) if "light" in allowed else None
        if player:
            views.append("media")
            # Source names travel whole: select_source needs the exact name. The knob cuts them
            # for display only (knob_ui.cpp render_picker_).
            sources = sources_of(snapshot.states[player])
            media[area_id] = {"entity": player, "sources": cuts.items(f"sources of {player}", sources, MAX_SOURCES)}
        if lamp:
            views.append("light")
            scenes = [{"id": sid, "label": cuts.label(snapshot.states[sid].attributes.get("friendly_name") or sid)}
                      for sid in area_scene_ids(snapshot, area_id)]
            light[area_id] = {"entity": lamp, "scenes": cuts.items(f"scenes of {lamp}", scenes, MAX_SCENES)}
            light_rooms.append(area_id)
        if "climate" in allowed and climate_sensors(snapshot, area_id):
            views.append("climate")
            climate_rooms.append({"id": area_id, "label": label, "outside": is_outside(snapshot, area_id)})
        if views:
            entries.append({"id": area_id, "label": label, "views": views})

    # The overview takes one slot of the carousel.
    entries = cuts.items("carousel", entries, MAX_CAROUSEL - 1)
    # Outside last (a stable sort keeps the order within); above the limit the inside rooms are cut
    # first, so the outside reading stays.
    inside = [r for r in climate_rooms if not r["outside"]]
    outside = [r for r in climate_rooms if r["outside"]][:MAX_CLIMATE_ROOMS]
    if len(inside) + len(outside) > MAX_CLIMATE_ROOMS:
        cuts.notes.append(f"climate rooms: {len(climate_rooms)} cut to {MAX_CLIMATE_ROOMS} (inside rooms first)")
        inside = inside[:MAX_CLIMATE_ROOMS - len(outside)]
    climate_rooms = inside + outside
    light_rooms = cuts.items("light rooms", light_rooms, MAX_LIGHT_ROOMS)
    # What no list keeps does not travel: media follows the carousel, a light also the Lights mode.
    kept = {e["id"] for e in entries}
    media = {k: v for k, v in media.items() if k in kept}
    light = {k: v for k, v in light.items() if k in kept or k in light_rooms}
    modes = [mode for mode, present in (("rooms", entries), ("climate", climate_rooms), ("media", media),
                                        ("lights", light_rooms)) if present]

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
        "modes": modes,
        "climate_rooms": climate_rooms,
        "light_rooms": light_rooms,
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
