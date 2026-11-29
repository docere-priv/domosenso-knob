"""KnobStore: the knob's per-room settings, in the integration's own storage (one file per config
entry, `.storage/domosenso_knob.<entry_id>`).

    {"areas": {"<area_id>": {"visible": true, "position": 0, "views": ["media", "light", "climate"],
                             "media_player": null, "scenes": null, "actions": [],
                             "zones": [], "on_scenes": {}}},
     "home_actions": [], "radar": {"enabled": false, "entity_id": null}}

`media_player: null` is the default player (the rooms sensor's, else the area's); `scenes: null` is
all the area's scenes in the default order, and so is an empty list (no favourites left is not "no
scenes": the Lights tap would do nothing). An action is {entity_id, label, icon, confirm}. `zones`:
the light entities the Light app offers after the room's own light, in order (Hue zones appear as
light groups); `on_scenes`: light entity -> the scene a tap "on" activates for that target instead of
its Hue smart scene (a patch merges into it; a null value removes one). An area with no entry has the
defaults.

The store is the truth: the last write wins, and the knob gets it on its next connect.
"""
from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN, VIEWS

STORAGE_VERSION = 1
# What a quick action may start (dispatch.py _ACTION_SERVICES).
ACTION_DOMAINS = ("automation", "button", "input_button", "scene", "script")

AREA_DEFAULTS: dict[str, Any] = {"visible": True, "position": 0, "views": list(VIEWS), "media_player": None,
                                 "scenes": None, "actions": [], "zones": [], "on_scenes": {}}
DEFAULTS: dict[str, Any] = {"areas": {}, "home_actions": [], "radar": {"enabled": False, "entity_id": None}}


# --- validation ---------------------------------------------------------------------------------


def _entity(value: Any, where: str, domains: tuple[str, ...] | None = None) -> str:
    if not isinstance(value, str) or "." not in value:
        raise ValueError(f"{where}: an entity id is needed, not {value!r}")
    if domains and value.split(".", 1)[0] not in domains:
        raise ValueError(f"{where}: {value} is not one of {', '.join(domains)}")
    return value


def _action(raw: Any, where: str) -> dict:
    """{entity_id, label, icon, confirm}; a missing label is the entity id."""
    if not isinstance(raw, Mapping):
        raise ValueError(f"{where}: an action is an object, not {raw!r}")
    entity_id = _entity(raw.get("entity_id"), where, ACTION_DOMAINS)
    label, icon, confirm = raw.get("label"), raw.get("icon"), raw.get("confirm", False)
    if label is not None and not isinstance(label, str):
        raise ValueError(f"{where}: label must be text")
    if icon is not None and not isinstance(icon, str):
        raise ValueError(f"{where}: icon must be text")
    if not isinstance(confirm, bool):
        raise ValueError(f"{where}: confirm must be true or false")
    return {"entity_id": entity_id, "label": label or entity_id, "icon": icon or None, "confirm": confirm}


def check_action(raw: Any, where: str = "quick action") -> dict:
    """One quick action checked and filled in ({entity_id, label, icon, confirm}); ValueError if
    it is not one."""
    return _action(raw, where)


def _actions(raw: Any, where: str) -> list[dict]:
    if not isinstance(raw, list):
        raise ValueError(f"{where}: a list of actions is needed")
    return [_action(item, f"{where}[{i}]") for i, item in enumerate(raw)]


def _bool(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{where}: true or false is needed, not {value!r}")
    return value


def _position(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{where}: a whole number is needed, not {value!r}")
    return value


def _views(value: Any, where: str) -> list[str]:
    if not isinstance(value, list) or any(v not in VIEWS for v in value):
        raise ValueError(f"{where}: a list of {', '.join(VIEWS)} is needed, not {value!r}")
    return list(dict.fromkeys(value))


def _player(value: Any, where: str) -> str:
    return _entity(value, where, ("media_player",))


def _scenes(value: Any, where: str) -> list[str] | None:
    """The favourites, or None (all scenes) for an empty list. A "scene" is whatever the area's
    scene list may hold and the knob can start: the home inputs' `scenes` may name scripts or
    buttons too (model.area_scenes), and dispatch starts any of ACTION_DOMAINS."""
    if not isinstance(value, list):
        raise ValueError(f"{where}: a list of scenes is needed")
    return list(dict.fromkeys(_entity(v, where, ACTION_DOMAINS) for v in value)) or None


def _zones(value: Any, where: str) -> list[str]:
    if not isinstance(value, list):
        raise ValueError(f"{where}: a list of lights is needed")
    return list(dict.fromkeys(_entity(v, where, ("light",)) for v in value))


def _on_scenes(value: Any, where: str, current: Any = None) -> dict[str, str]:
    """`current` with `value` merged in: light -> scene; a null scene removes that light's entry."""
    if not isinstance(value, Mapping):
        raise ValueError(f"{where}: an object of light -> scene is needed")
    out = dict(current) if isinstance(current, Mapping) else {}
    for light, scene in value.items():
        _entity(light, where, ("light",))
        if scene is None:
            out.pop(light, None)
        else:
            out[light] = _entity(scene, f"{where}.{light}", ("scene",))
    return out


_AREA_FIELDS: dict[str, Callable[[Any, str], Any]] = {
    "visible": _bool, "position": _position, "views": _views, "media_player": _player, "scenes": _scenes,
    "actions": _actions, "zones": _zones, "on_scenes": _on_scenes,
}
# The fields whose patch merges into the current value (dicts merge) instead of replacing it.
_MERGED_FIELDS = frozenset({"on_scenes"})
_RADAR_FIELDS: dict[str, Callable[[Any, str], Any]] = {
    "enabled": _bool, "entity_id": lambda v, w: _entity(v, w, ("binary_sensor",)),
}


def _merge_fields(current: Mapping[str, Any], patch: Any, fields: Mapping[str, Callable], defaults: Mapping,
                  where: str) -> dict:
    """`current` with `patch` applied: each field checked; null puts a field back to its default."""
    if not isinstance(patch, Mapping):
        raise ValueError(f"{where}: an object is needed")
    out = copy.deepcopy(dict(current))
    for key, value in patch.items():
        if key not in fields:
            raise ValueError(f"{where}: unknown setting {key!r}")
        if value is None:
            out[key] = copy.deepcopy(defaults[key])
        elif key in _MERGED_FIELDS:
            out[key] = fields[key](value, f"{where}.{key}", out.get(key))
        else:
            out[key] = fields[key](value, f"{where}.{key}")
    return out


def merge(data: Mapping[str, Any], patch: Any) -> dict:
    """`data` with `patch` deep-merged: dicts merge, lists are replaced and null clears (a field back
    to its default; an area back to all defaults). Raises ValueError for anything not a setting, and
    then nothing is changed."""
    if not isinstance(patch, Mapping):
        raise ValueError("the patch must be an object")
    unknown = set(patch) - set(DEFAULTS)
    if unknown:
        raise ValueError(f"unknown settings: {', '.join(sorted(unknown))}")
    out = copy.deepcopy(dict(data))
    if "areas" in patch:
        areas = patch["areas"]
        if areas is None:
            out["areas"] = {}
        elif not isinstance(areas, Mapping):
            raise ValueError("areas: an object of area ids is needed")
        else:
            for area_id, area_patch in areas.items():
                if area_patch is None:
                    out["areas"].pop(area_id, None)
                    continue
                current = out["areas"].get(area_id) or AREA_DEFAULTS
                out["areas"][area_id] = _merge_fields(current, area_patch, _AREA_FIELDS, AREA_DEFAULTS,
                                                      f"areas.{area_id}")
    if "home_actions" in patch:
        out["home_actions"] = [] if patch["home_actions"] is None else _actions(patch["home_actions"],
                                                                               "home_actions")
    if "radar" in patch:
        radar = DEFAULTS["radar"] if patch["radar"] is None else patch["radar"]
        out["radar"] = _merge_fields(out["radar"], radar, _RADAR_FIELDS, DEFAULTS["radar"], "radar")
    return out


def normalize(raw: Any) -> dict:
    """Stored data with every default filled in; whatever does not check out is dropped, so a
    damaged file costs a setting, not the knob."""
    out = copy.deepcopy(DEFAULTS)
    if not isinstance(raw, Mapping):
        return out
    areas = raw.get("areas")
    for area_id, area in areas.items() if isinstance(areas, Mapping) else ():
        if not isinstance(area_id, str) or not isinstance(area, Mapping):
            continue
        clean = copy.deepcopy(AREA_DEFAULTS)
        for key, value in area.items():
            try:
                clean = _merge_fields(clean, {key: value}, _AREA_FIELDS, AREA_DEFAULTS, f"areas.{area_id}")
            except ValueError:
                continue
        out["areas"][area_id] = clean
    for key in ("home_actions", "radar"):
        if key in raw:
            try:
                out = merge(out, {key: raw[key]})
            except ValueError:
                continue
    return out


def area_settings(data: Mapping[str, Any], area_id: str) -> dict:
    """An area's settings, its defaults where it has none."""
    return {**AREA_DEFAULTS, **(data.get("areas", {}).get(area_id) or {})}


# --- the store ----------------------------------------------------------------------------------


class KnobStore:
    """One config entry's settings, kept by Home Assistant's storage helper."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}")
        self.data: dict = copy.deepcopy(DEFAULTS)
        self._loaded = False

    async def async_load(self) -> dict:
        if not self._loaded:
            self.data = normalize(await self._store.async_load())
            self._loaded = True
        return self.data

    async def async_update(self, patch: Mapping[str, Any]) -> dict:
        """Apply a patch (see `merge`) and save it; returns the new data."""
        await self.async_load()
        self.data = merge(self.data, patch)
        await self._store.async_save(self.data)
        return self.data

    async def async_remove(self) -> None:
        await self._store.async_remove()


def store_entities(data: Mapping[str, Any]) -> set[str]:
    """Every entity the settings name: players, scenes, actions, zones and their on-scenes, the radar."""
    out = {a["entity_id"] for a in data.get("home_actions", ())}
    for area in data.get("areas", {}).values():
        if area.get("media_player"):
            out.add(area["media_player"])
        out.update(area.get("scenes") or ())
        out.update(a["entity_id"] for a in area.get("actions", ()))
        out.update(area.get("zones") or ())
        for light, scene in (area.get("on_scenes") or {}).items():
            out.update((light, scene))
    if data.get("radar", {}).get("entity_id"):
        out.add(data["radar"]["entity_id"])
    return out


def resolve(data: Mapping[str, Any], exists: Callable[[str], bool], warned: set[str],
            warn: Callable[[str], None], *, unavailable: Callable[[str], bool] | None = None,
            quiet_unavailable: bool = False) -> dict:
    """The settings as the model uses them: a light zone Home Assistant no longer has is left out, a
    gone scene for turning a light on falls back to its smart scene; an overridden player that Home Assistant no longer has,
    or that is unavailable or unknown (`unavailable`), falls back to the default (None), and so do
    favourite scenes that are all gone (a gone one is left out of the list). A gone quick action is
    not shown (the model leaves out what has no state) and a gone radar sensor follows nothing;
    both are only warned about here. The stored data keeps the owner's choice, for when the entity
    comes back.

    `warned` is the caller's memory, updated in place: each gone entity is warned about once until
    it comes back. `quiet_unavailable` (Home Assistant still starting): an unavailable player falls
    back without a warning, and is warned about once it is still unavailable later.
    """
    view = copy.deepcopy(dict(data))
    gone: dict[str, str] = {}
    quiet: set[str] = set()
    for area_id, area in view.get("areas", {}).items():
        player = area.get("media_player")
        if player and not exists(player):
            gone[f"{area_id}:{player}"] = (f"the media player {player} chosen for area {area_id} is gone; "
                                           "the default player is used")
            area["media_player"] = None
        elif player and unavailable is not None and unavailable(player):
            key = f"{area_id}:{player}"
            gone[key] = (f"the media player {player} chosen for area {area_id} is unavailable; "
                         "the default player is used")
            if quiet_unavailable:
                quiet.add(key)
            area["media_player"] = None
        scenes = area.get("scenes")
        if scenes:
            kept = [s for s in scenes if exists(s)]
            for scene in scenes:
                if scene not in kept:
                    gone[f"{area_id}:{scene}"] = (f"the favourite scene {scene} of area {area_id} is gone; "
                                                  + ("it is left out" if kept else "all scenes are used"))
            area["scenes"] = kept or None
        zones = area.get("zones") or []
        for zone in zones:
            if not exists(zone):
                gone[f"{area_id}:{zone}"] = f"the light zone {zone} of area {area_id} is gone; it is left out"
        area["zones"] = [z for z in zones if exists(z)]
        on_scenes = area.get("on_scenes") or {}
        for light, scene in on_scenes.items():
            if exists(light) and not exists(scene):
                gone[f"{area_id}:{light}:{scene}"] = (f"the scene {scene} chosen for turning on {light} in area "
                                                      f"{area_id} is gone; its smart scene is used")
        area["on_scenes"] = {light: scene for light, scene in on_scenes.items() if exists(light) and exists(scene)}
    lists = [("the apartment", view.get("home_actions", ()))]
    lists += [(f"area {area_id}", area.get("actions", ())) for area_id, area in view.get("areas", {}).items()]
    for where, actions in lists:
        for action in actions or ():
            entity = action.get("entity_id")
            if entity and not exists(entity):
                gone[f"action:{where}:{entity}"] = (f"the quick action {entity} of {where} is gone; "
                                                    "it is not shown")
    radar = (view.get("radar") or {}).get("entity_id") if (view.get("radar") or {}).get("enabled") else None
    if radar and not exists(radar):
        gone[f"radar:{radar}"] = f"the radar's presence sensor {radar} is gone; the screen only dims"
    for key, note in gone.items():
        if key not in warned and key not in quiet:
            warn(note)
    warned.clear()
    warned.update(set(gone) - quiet)
    return view
