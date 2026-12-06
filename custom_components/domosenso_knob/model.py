"""The model of the knob protocol v2: the knob's own room (its device's area) and what it offers,
the launcher's apps, and the other rooms Home summarises.

Pure Python: nothing here imports Home Assistant. The integration's adapter (a later task) fills a
`Snapshot` from Home Assistant's registries and states, then calls `build_model`.

The choice rules are ported from Pocket (catalog, components/pocket/cards/lib/): each function
names the JavaScript function it mirrors, and tests/test_pocket_parity.py holds Pocket's own cases.
"""
from __future__ import annotations

import json
import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .const import (
    APPS, AUDIO_COMPONENT, AUDIO_NODE_PREFIX, AUDIO_OFFSET, CLIMATE_DEVICE_CLASSES, CLIMATE_READINGS, HOME_ID, MAX_ACTIONS, MAX_HOME, MAX_LABEL, MAX_MODEL_BYTES,
    HUE_STATIC_SCENE_ATTRIBUTES, MAX_SCENES, MAX_SHORTCUTS, MAX_SOURCES, MAX_TARGETS, MODEL_WARN_BYTES, PROTOCOL_VERSION,
    MAX_SCREEN_APPS, SCREEN_CONTRACT, SCREEN_TINT_BY_COMPONENT, SCREEN_TINT_OTHER, SCREEN_TINTS, STRINGS, VIEWS)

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
    audio_boards: area id -> the audio-sensor boards in it (the adapter finds them in the device
        registry), each `{level: <its Sound level sensor>, node: <its ESPHome hostname>|None}`.
    entity_devices: entity id -> its device id, for the lights and scenes the registry places on a
        device, in registry order (a Hue group's light and its scenes share the group's device).
    """

    areas: tuple[Area, ...] = ()
    entities_by_area: Mapping[str, Sequence[str]] = field(default_factory=dict)
    states: Mapping[str, EntityState] = field(default_factory=dict)
    rooms: tuple[Mapping[str, Any], ...] = ()
    store: Mapping[str, Any] | None = None
    settings: Mapping[str, Any] | None = None
    audio_boards: Mapping[str, Sequence[Mapping[str, Any]]] = field(default_factory=dict)
    entity_devices: Mapping[str, str] = field(default_factory=dict)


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
    wifi_off_after_min: int = 15
    dim_level: int = 10
    active_level: int = 40
    start_view: str = "last"
    volume_step: int = 1
    brightness_step: int = 5
    actions: tuple[QuickAction, ...] = ()
    # The screens switched off (their sensors' ids, const.OPT_SCREENS_OFF): every other found screen
    # is a Screen app.
    screens_off: tuple[str, ...] = ()


def snapshot_from_dict(raw: Mapping[str, Any]) -> Snapshot:
    """A Snapshot from plain data (tests, fixtures)."""
    return Snapshot(
        areas=tuple(Area(a["id"], a["name"]) for a in raw.get("areas", [])),
        entities_by_area={k: tuple(v) for k, v in raw.get("entities_by_area", {}).items()},
        states={k: EntityState(v["state"], v.get("attributes", {})) for k, v in raw.get("states", {}).items()},
        rooms=tuple(raw.get("rooms", [])),
        store=raw.get("store"),
        settings=raw.get("settings"),
        audio_boards={k: tuple(v) for k, v in raw.get("audio_boards", {}).items()},
        entity_devices=dict(raw.get("entity_devices", {})),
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
                                     "scenes": None, "actions": [], "zones": [], "on_scenes": {}}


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



# --- the Light app's targets: the room's light, then its zones ------------------------------------


def light_targets(snapshot: Snapshot, area_id: str) -> list[str]:
    """The lights the Light app drives, as its `views` setting allows: the area's light
    (chosen_light), then each zone of the settings in its order; a zone Home Assistant no longer
    has, or one listed twice, is left out. Uncut (the model cuts to MAX_TARGETS)."""
    area = knob_area(snapshot, area_id)
    if "light" not in area["views"]:
        return []
    room = chosen_light(snapshot, area_id)
    out = [room] if room else []
    for zone in area["zones"] or ():
        if isinstance(zone, str) and zone.startswith("light.") and zone in snapshot.states and zone not in out:
            out.append(zone)
    return out


def _hue_group_type(state: EntityState | None) -> str | None:
    attrs = state.attributes if state is not None else {}
    kind = attrs.get("hue_type")
    return kind if attrs.get("is_hue_group") and isinstance(kind, str) else None


def group_scenes(snapshot: Snapshot, light: str) -> list[str]:
    """The scenes of a light's Hue group: the scene entities on the light's device (Hue places a
    room's or a zone's grouped light and its scenes on the group's device), then those whose
    `group_name` and `group_type` are the light's name and Hue type (for a light without a device
    link). Only scenes Home Assistant has; [] for a light that is no Hue group and has no device
    scenes."""
    out: list[str] = []
    device = snapshot.entity_devices.get(light)
    if device:
        out = [e for e, d in snapshot.entity_devices.items()
               if d == device and e.startswith("scene.") and e in snapshot.states]
    state = snapshot.states.get(light)
    kind = _hue_group_type(state)
    name = state.attributes.get("friendly_name") if state is not None else None
    if kind and isinstance(name, str) and name:
        for entity in snapshot.states:
            if not entity.startswith("scene.") or entity in out:
                continue
            attrs = snapshot.states[entity].attributes
            if attrs.get("group_type") == kind and str(attrs.get("group_name", "")).casefold() == name.casefold():
                out.append(entity)
    return out


def is_smart_scene(state: EntityState | None) -> bool:
    """A Hue smart scene (time of day): a scene of a Hue group (`group_name`, `group_type`) with
    `is_active` (only smart scenes carry it) and without the static attributes an ordinary Hue
    scene carries (brightness, speed, is_dynamic)."""
    if state is None:
        return False
    attrs = state.attributes
    return ("group_name" in attrs and "group_type" in attrs and "is_active" in attrs
            and not any(a in attrs for a in HUE_STATIC_SCENE_ATTRIBUTES))


def smart_scene(snapshot: Snapshot, light: str) -> str | None:
    """The light's Hue smart scene (the first of its group's scenes that is one), None without."""
    return next((s for s in group_scenes(snapshot, light) if is_smart_scene(snapshot.states.get(s))), None)


def on_scene(snapshot: Snapshot, area_id: str, light: str) -> str | None:
    """What a tap "on" activates for a target: the settings' scene for it while Home Assistant has
    it, else the light's smart scene, else None (light.turn_on)."""
    override = (knob_area(snapshot, area_id)["on_scenes"] or {}).get(light)
    if isinstance(override, str) and override in snapshot.states:
        return override
    return smart_scene(snapshot, light)


def target_scenes(snapshot: Snapshot, area_id: str, light: str) -> list[str]:
    """A target's scenes: the room's light has the area's (area_scene_ids: the favourites, else all),
    a zone its Hue group's (group_scenes)."""
    if light == chosen_light(snapshot, area_id):
        return area_scene_ids(snapshot, area_id)
    return group_scenes(snapshot, light)

def climate_sensors(snapshot: Snapshot, area_id: str) -> dict[str, str]:
    """The area's Climate & air readings, values key -> sensor: the home inputs' room's `climate` and
    `air` sensors, then the area's own sensors by device class for the keys still missing. Only
    sensors Home Assistant has. One definition for the model's `room.climate`, Home's summaries, the
    climate view's values and the settings card's `has.climate`."""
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


def _is_number(state: EntityState | None) -> bool:
    if state is None or state.state in GONE:
        return False
    try:
        return math.isfinite(float(state.state))
    except (TypeError, ValueError):
        return False


def sound_sensors(snapshot: Snapshot, area_id: str) -> tuple[str, str | None] | None:
    """(level sensor, offset sensor or None) of the area's audio-sensor board, None without one.

    The board: the first in the area with a Sound level sensor. Its offset: the audio-sensor
    template sensor `sensor.*_spl_offset` whose `area` attribute is the area's name, else
    `sensor.<room>_spl_offset` where `audio-sensor-<room>` is the board's hostname (the component's
    default id_prefix). Found whether or not it has a number now (the caller watches it)."""
    board = next((b for b in snapshot.audio_boards.get(area_id, ()) if b.get("level")), None)
    if board is None:
        return None
    name = next((a.name for a in snapshot.areas if a.id == area_id), None)
    offset = None
    if name:
        wanted = name.casefold()
        offset = next((e for e in snapshot.states if e.startswith("sensor.") and e.endswith("_spl_offset")
                       and snapshot.states[e].attributes.get("component") == AUDIO_COMPONENT
                       and str(snapshot.states[e].attributes.get("area", "")).casefold() == wanted), None)
    node = board.get("node")
    if offset is None and isinstance(node, str) and node.startswith(AUDIO_NODE_PREFIX):
        guess = AUDIO_OFFSET.format(prefix=node.removeprefix(AUDIO_NODE_PREFIX).replace("-", "_"))
        offset = guess if guess in snapshot.states else None
    return board["level"], offset


def spl_offset(snapshot: Snapshot, offset: str | None) -> str | None:
    """The offset sensor when it turns dBFS into dB SPL: whenever it has a finite number, calibrated
    or an estimate (the board's `<prefix>_spl_calibrated` off), as the Ramka shows it. None: the
    knob shows dBFS."""
    return offset if offset and _is_number(snapshot.states.get(offset)) else None


def area_sound(snapshot: Snapshot, area_id: str) -> dict | None:
    """The model's `sound` of an area: its level sensor, its offset while that gives dB SPL
    (spl_offset; the unit is then dB, else the board's dBFS and `offset` null), None without a
    board or with Media hidden by the `views` setting (Sound is a Media subpage)."""
    if "media" not in knob_area(snapshot, area_id)["views"]:
        return None
    found = sound_sensors(snapshot, area_id)
    if found is None:
        return None
    level, offset = found
    offset = spl_offset(snapshot, offset)
    return {"entity": level, "offset": offset, "unit": "dB" if offset else "dBFS"}


def comfort_room(snapshot: Snapshot, area_id: str) -> str:
    """The room id climate-air names the area's comfort helpers by: `outside` for an outside area,
    else the home inputs' room on the area, else the area id."""
    if is_outside(snapshot, area_id):
        return "outside"
    room = _defaults_by_area(snapshot).get(area_id)
    return room["id"] if room and room.get("id") else area_id


def area_parts(snapshot: Snapshot, area_id: str) -> dict[str, Any]:
    """What the knob shows of an area, as its `views` setting allows: `player` (area_player),
    `light` (chosen_light) and `climate` (whether it has Climate & air readings). One definition for
    the room's apps, Home's summaries and the values."""
    allowed = knob_area(snapshot, area_id)["views"]
    return {"player": area_player(snapshot, area_id) if "media" in allowed else None,
            "light": chosen_light(snapshot, area_id) if "light" in allowed else None,
            "climate": "climate" in allowed and bool(climate_sensors(snapshot, area_id))}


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


# --- the Screen app: a screen that offers the screen contract -------------------------------------


def _screen_label(entity: str, state: EntityState) -> str:
    label = state.attributes.get("label") or state.attributes.get("friendly_name")
    return label if isinstance(label, str) and label else entity


def speaks_contract(value: Any) -> bool:
    """Whether a `screen_contract` attribute is the version the knob speaks: the number, or text
    that reads as that whole number (a template sensor's attributes can arrive rendered as text)."""
    if isinstance(value, bool):
        return False
    if isinstance(value, str):
        try:
            value = int(value.strip())
        except ValueError:
            return False
    return isinstance(value, (int, float)) and value == SCREEN_CONTRACT


def screens(snapshot: Snapshot) -> list[dict]:
    """The screens Home Assistant has, by entity id: each `sensor.*_screen` whose
    `screen_contract` is the one the knob speaks (SCREEN_CONTRACT), as
    `{entity, label, area, component}` (`area`: the area id the screen says it is in, or None;
    `component`: the catalog component it says it comes from, or None). An unavailable sensor has
    no attributes, so it is not found."""
    out = []
    for entity in sorted(e for e in snapshot.states if e.startswith("sensor.") and e.endswith("_screen")):
        state = snapshot.states[entity]
        if not speaks_contract(state.attributes.get("screen_contract")):
            continue
        area = state.attributes.get("area")
        component = state.attributes.get("component")
        out.append({"entity": entity, "label": _screen_label(entity, state),
                    "area": area if isinstance(area, str) and area else None,
                    "component": component if isinstance(component, str) and component else None})
    return out


def screen_apps(snapshot: Snapshot, settings: KnobSettings, room: str | None) -> list[dict]:
    """The Screen apps (amendment 26): every found screen not switched off, those in the knob's
    room first, then the others, each group by label, then by entity id; each `{entity, label,
    tint, component}`. The tint follows the screen's component (SCREEN_TINT_BY_COMPONENT, else
    SCREEN_TINT_OTHER); one already taken goes to the next free of SCREEN_TINTS, in this order.
    Not cut here: the caller cuts to MAX_SCREEN_APPS."""
    found = [s for s in screens(snapshot) if s["entity"] not in settings.screens_off]
    found.sort(key=lambda s: (not (room and s["area"] == room), s["label"].casefold(), s["entity"]))
    taken: set[str] = set()
    for item in found:
        tint = SCREEN_TINT_BY_COMPONENT.get(item["component"] or "", SCREEN_TINT_OTHER)
        if tint in taken:
            tint = next((t for t in SCREEN_TINTS if t not in taken), tint)
        taken.add(tint)
        item["tint"] = tint
    return found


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


def build_model(snapshot: Snapshot, settings: KnobSettings, lang: str, *, room: str | None,
                logged_cuts: set[str] | None = None) -> dict:
    """The `model` variable of knob_set_model, as a dict (the caller JSON-encodes it).

    `room`: the knob's own area (its device's area in Home Assistant), None when it has none: the
    model then has Home only (`room: null`, no `media`, `light`, `shortcuts` or `screens`).
    `logged_cuts`: a set the caller keeps between builds; the firmware-limit warnings then name
    each cut once until it changes. Without it every build warns.
    """
    cuts = _Cuts()
    strings = STRINGS.get(lang, STRINGS["en"])
    model: dict[str, Any] = {"v": PROTOCOL_VERSION, "lang": lang, "strings": dict(strings), "room": None}

    if room is not None:
        # The room is the knob's own even when the settings hide it from Home elsewhere; its
        # `views` setting still hides its parts.
        parts = area_parts(snapshot, room)
        model["room"] = {"id": room, "label": cuts.label(_area_name(snapshot, room, lang)),
                         "climate": parts["climate"]}
        if parts["player"]:
            # Source names travel whole: select_source needs the exact name. The knob cuts them
            # for display only.
            sources = sources_of(snapshot.states[parts["player"]])
            model["media"] = {"entity": parts["player"],
                              "sources": cuts.items(f"sources of {parts['player']}", sources, MAX_SOURCES)}
        sound = area_sound(snapshot, room)
        if sound:
            model["sound"] = sound
        targets = _light_targets(snapshot, room, lang, cuts)
        if targets:
            model["light"] = {"targets": targets}
        shortcuts = _shortcuts(snapshot, settings, room, cuts)
        if shortcuts:
            model["shortcuts"] = shortcuts
        apps = [s for s in screen_apps(snapshot, settings, room) if snapshot.states[s["entity"]].state not in GONE]
        apps = cuts.items("screens", apps, MAX_SCREEN_APPS)
        if apps:
            model["screens"] = [{"entity": s["entity"], "label": cuts.label(s["label"]), "tint": s["tint"]}
                                for s in apps]
            # Amendment 24's one screen, for one version: a knob not yet flashed keeps its Screen app.
            model["screen"] = {"entity": apps[0]["entity"], "label": model["screens"][0]["label"]}

    others = [{"id": a, "label": cuts.label(_area_name(snapshot, a, lang))} for a in visible_area_ids(snapshot)
              if a != room and _has_summary(area_parts(snapshot, a))]
    # The overview takes one slot.
    model["home"] = [{"id": HOME_ID, "label": cuts.label(strings["apartment"])},
                     *cuts.items("home", others, MAX_HOME - 1)]
    # Home always has the overview.
    present = {"shortcuts": "shortcuts" in model, "media": "media" in model, "light": "light" in model,
               "screen": "screens" in model, "home": True}
    model["apps"] = [app for app in APPS if present[app]]
    # The keys in the order the protocol lists them.
    model = {k: model[k] for k in ("v", "lang", "strings", "room", "apps", "media", "sound", "light", "shortcuts",
                                    "screens", "screen", "home")
             if k in model}
    fit_model(model, cuts)
    cuts.log(logged_cuts)
    return model


def _light_targets(snapshot: Snapshot, room: str, lang: str, cuts: _Cuts) -> list[dict]:
    """The model's light targets: the room's light named by the room, each zone by its own name,
    each with its scenes (cut to MAX_SCENES) and its on_scene."""
    out = []
    room_light = chosen_light(snapshot, room)
    for lamp in cuts.items(f"light targets of {room}", light_targets(snapshot, room), MAX_TARGETS):
        name = (_area_name(snapshot, room, lang) if lamp == room_light
                else snapshot.states[lamp].attributes.get("friendly_name") or lamp)
        scenes = [{"id": sid, "label": cuts.label(snapshot.states[sid].attributes.get("friendly_name") or sid)}
                  for sid in target_scenes(snapshot, room, lamp)]
        out.append({"entity": lamp, "label": cuts.label(str(name)),
                    "scenes": cuts.items(f"scenes of {lamp}", scenes, MAX_SCENES),
                    "on_scene": on_scene(snapshot, room, lamp)})
    return out


def _has_summary(parts: Mapping[str, Any]) -> bool:
    return bool(parts["player"] or parts["light"] or parts["climate"])


def _shortcuts(snapshot: Snapshot, settings: KnobSettings, room: str, cuts: _Cuts) -> list[dict]:
    """The room's quick actions, then the apartment's, each list cut to MAX_ACTIONS. An entity Home
    Assistant no longer has (renamed, deleted) is left out: no dead button."""
    lists: dict[str | None, list[dict]] = {room: [], None: []}
    for action in settings.actions:
        if action.area not in lists or action.entity_id not in snapshot.states:
            continue
        lists[action.area].append({"id": action.entity_id, "label": cuts.label(action.label), "icon": action.icon,
                                   "confirm": action.confirm})
    out = (cuts.items(f"shortcuts of {room}", lists[room], MAX_ACTIONS)
           + cuts.items("shortcuts of the apartment", lists[None], MAX_ACTIONS))
    return cuts.items("shortcuts", out, MAX_SHORTCUTS)


def model_bytes(model: Mapping[str, Any]) -> int:
    """The model's length as the knob receives it: the JSON text the coordinator sends (compact,
    UTF-8, not ASCII-escaped)."""
    return len(json.dumps(model, ensure_ascii=False, separators=(",", ":")).encode())


def fit_model(model: dict, cuts: _Cuts) -> None:
    """Keep the model within the knob's MAX_MODEL_BYTES, which refuses a larger one: cut a scene of
    the light target with the most scenes (the later one of equals), then the room's last source,
    until it fits. Each cut is noted once; above MODEL_WARN_BYTES a note says so."""
    size = model_bytes(model)
    targets = (model.get("light") or {}).get("targets", [])
    scenes_before: dict[str, int] = {}
    while size > MAX_MODEL_BYTES and any(t["scenes"] for t in targets):
        target = max(reversed(targets), key=lambda t: len(t["scenes"]))
        scenes_before.setdefault(target["entity"], len(target["scenes"]))
        target["scenes"].pop()
        size = model_bytes(model)
    for target in targets:
        if target["entity"] in scenes_before:
            cuts.notes.append(f"scenes of {target['entity']}: {scenes_before[target['entity']]} cut to "
                              f"{len(target['scenes'])} to fit the model in {MAX_MODEL_BYTES} bytes")
    media = model.get("media")
    sources_before = len(media["sources"]) if media else 0
    while size > MAX_MODEL_BYTES and media and media["sources"]:
        media["sources"].pop()
        size = model_bytes(model)
    if media and len(media["sources"]) != sources_before:
        cuts.notes.append(f"sources of {media['entity']}: {sources_before} cut to "
                          f"{len(media['sources'])} to fit the model in {MAX_MODEL_BYTES} bytes")
    if size > MAX_MODEL_BYTES:
        cuts.notes.append(f"model still above {MAX_MODEL_BYTES} bytes after cutting scenes and sources: "
                          "the knob refuses it and keeps its previous model")
    elif size > MODEL_WARN_BYTES:
        cuts.notes.append(f"model above {MODEL_WARN_BYTES} bytes, near the knob's limit of {MAX_MODEL_BYTES}")
