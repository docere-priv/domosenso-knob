"""The `values` variable of knob_set_values: what the current view of the knob shows right now.

Pure Python: nothing here imports Home Assistant.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .const import AIR_FALLING, AIR_LIMIT, COMFORT_LIMIT, HOME_ID, MEDIA_ID
from .model import (
    GONE, EntityState, Snapshot, area_name, climate_sensors, comfort_room, resolve_media_area)


def _percent(value: float) -> int:
    return max(0, min(100, round(value)))


def _number(state: EntityState | None) -> int | float | None:
    if state is None or state.state in GONE:
        return None
    try:
        number = float(state.state)
    except ValueError:
        return None
    return int(number) if number.is_integer() else number


def _media(snapshot: Snapshot, entity: str | None) -> dict:
    state = snapshot.states.get(entity) if entity else None
    if state is None:
        return {"state": "unavailable"}
    out: dict[str, Any] = {"state": state.state}
    attrs = state.attributes
    # An off or unavailable player shows no track, but keeps the last volume Home Assistant knows.
    if state.state not in GONE and state.state != "off":
        for key, attr in (("title", "media_title"), ("artist", "media_artist"), ("source", "source")):
            if attrs.get(attr):
                out[key] = attrs[attr]
    level = attrs.get("volume_level")
    if isinstance(level, (int, float)):
        out["volume"] = _percent(level * 100)
    return out


def _latest_scene(snapshot: Snapshot, scenes: list[dict]) -> str | None:
    """Inference: a scene has no "active" state, only the time it was last activated, so the one
    activated last is taken as the current one."""
    best: tuple[datetime, str] | None = None
    for scene in scenes:
        state = snapshot.states.get(scene["id"])
        try:
            when = datetime.fromisoformat(state.state) if state else None
        except ValueError:
            when = None
        if when and (best is None or when > best[0]):
            best = (when, scene["id"])
    return best[1] if best else None


def _light(snapshot: Snapshot, model: dict, area: str) -> dict:
    entry = model["light"].get(area, {})
    state = snapshot.states.get(entry.get("entity", ""))
    on = state is not None and state.state == "on"
    brightness = 0
    if on:
        raw = state.attributes.get("brightness")
        brightness = _percent(raw / 255 * 100) if isinstance(raw, (int, float)) else 100
    return {"on": on, "brightness": brightness, "scene": _latest_scene(snapshot, entry.get("scenes", [])) if on else None}


def _reading(snapshot: Snapshot, section: str, key: str) -> int | float | None:
    """The first room of the home inputs whose `<section>.<key>` sensor has a number."""
    for room in snapshot.rooms:
        entity = (room.get(section) or {}).get(key)
        value = _number(snapshot.states.get(entity)) if entity else None
        if value is not None:
            return value
    return None


def _overview_player(snapshot: Snapshot, model: dict) -> tuple[str, str, str | None] | None:
    """(room label, state, title) of the first playing player of the model, else of the first.
    The player is named by its room (the carousel's label): an entity's own name ("virtual audio")
    can mean nothing to the person holding the knob. The title only while playing or paused."""
    rooms = [(area["label"], entry["entity"]) for area in model["carousel"]
             if (entry := model["media"].get(area["id"]))]
    states = [(label, snapshot.states[p]) for label, p in rooms if p in snapshot.states]
    pick = next((s for s in states if s[1].state == "playing"), states[0] if states else None)
    if pick is None:
        return None
    label, state = pick
    title = state.attributes.get("media_title") if state.state in ("playing", "paused") else None
    return (label, state.state, title if isinstance(title, str) and title else None)


# --- Climate & air: the levels of Pocket's lib/level.js, from climate-air's helpers ---------------

_RANK = {"good": 0, "fair": 1, "poor": 2}


def _limit(snapshot: Snapshot, entity: str) -> float | None:
    value = _number(snapshot.states.get(entity))
    return float(value) if value is not None else None


def _air_level(value: float, reading: str, fair: float | None, poor: float | None) -> str | None:
    """Pocket's level() `rising` (higher is worse: from fair fair, from poor poor) or `falling`
    (the score: below fair fair, below poor poor); None without both limits."""
    if fair is None or poor is None:
        return None
    if reading in AIR_FALLING:
        return "poor" if value < poor else "fair" if value < fair else "good"
    return "poor" if value >= poor else "fair" if value >= fair else "good"


def _range_level(value: float, low: float | None, high: float | None) -> str | None:
    """Pocket's level() `range`: within the comfort range (edges included) good, outside poor."""
    if low is None or high is None:
        return None
    return "good" if low <= value <= high else "poor"


def _climate(snapshot: Snapshot, area: str) -> dict:
    """The readings the area has (a gone one is null), `levels`: each air reading's own level (one
    without a number or without its limits is left out), `level`: the worst of all readings,
    temperature and humidity included, and `air_level`: the worst of the air readings only (what
    the knob's "Air" words say; a warm room with good air is not "Air poor"). Each level is null
    when no reading it covers has both a number and its limits."""
    out: dict[str, Any] = {}
    levels: dict[str, str] = {}
    worst: str | None = None
    room = comfort_room(snapshot, area)
    for key, entity in climate_sensors(snapshot, area).items():
        value = _number(snapshot.states.get(entity))
        out[key] = value
        if value is None:
            continue
        if key in ("temp", "humidity"):
            name = "temp" if key == "temp" else "humidity"
            found = _range_level(value, _limit(snapshot, COMFORT_LIMIT.format(room=room, bound=f"{name}_low")),
                                 _limit(snapshot, COMFORT_LIMIT.format(room=room, bound=f"{name}_high")))
        else:
            found = _air_level(value, key, _limit(snapshot, AIR_LIMIT.format(reading=key, bound="fair")),
                               _limit(snapshot, AIR_LIMIT.format(reading=key, bound="poor")))
            if found:
                levels[key] = found
        if found and (worst is None or _RANK[found] > _RANK[worst]):
            worst = found
    out["levels"] = levels
    out["level"] = worst
    out["air_level"] = max(levels.values(), key=_RANK.__getitem__) if levels else None
    return out


def _summary(snapshot: Snapshot, model: dict, area: str) -> dict:
    """A room tile's discreet summary: only what the room has. Temperature, humidity, the room's
    level and its air level from its Climate & air readings (when the lens shows it), its player's
    state (the title while playing or paused) and its light."""
    out: dict[str, Any] = {}
    if any(r["id"] == area for r in model.get("climate_rooms", ())):
        climate = _climate(snapshot, area)
        if isinstance(climate.get("temp"), (int, float)):
            temp = round(float(climate["temp"]), 1)
            out["temp"] = int(temp) if temp.is_integer() else temp  # as _number sends it
        if isinstance(climate.get("humidity"), (int, float)):
            out["humidity"] = round(climate["humidity"])
        if climate["level"]:
            out["level"] = climate["level"]
        if climate["air_level"]:
            out["air_level"] = climate["air_level"]
    if area in model.get("media", {}):
        full = _media(snapshot, model["media"][area]["entity"])
        out["media"] = {"state": full["state"]}
        if full["state"] in ("playing", "paused") and full.get("title"):
            out["media"]["title"] = full["title"]
    if area in model.get("light", {}):
        lamp = _light(snapshot, model, area)
        out["light"] = {"on": lamp["on"], **({"brightness": lamp["brightness"]} if lamp["on"] else {})}
    return out


def _area_label(snapshot: Snapshot, model: dict, area: str) -> str:
    for entry in model.get("carousel", ()):
        if entry["id"] == area:
            return entry["label"]
    return area_name(snapshot, area, model.get("lang", "en"))


def build_values(snapshot: Snapshot, model: dict, area: str, view: str, *, media_last: str | None = None) -> dict:
    """The values of one view: only the keys it needs, plus `overview` for the home entry.

    `media_last`: the last area the knob used for media, for the pseudo-area `_media`
    (model.resolve_media_area); its values add `media.area_label`."""
    out: dict[str, Any] = {"area": area, "view": view}
    if area == HOME_ID:
        player = _overview_player(snapshot, model)
        out["overview"] = {
            "temp": _reading(snapshot, "climate", "temperature"),
            "co2": _reading(snapshot, "air", "co2"),
            "aq": _reading(snapshot, "air", "score"),
            # `player` (the room's label) and `player_state` let the knob translate the state
            # through the model's strings; `playing` ("<room> · <state>", untranslated) stays for
            # older firmware.
            "playing": f"{player[0]} · {player[1]}" if player else None,
            "player": player[0] if player else None,
            "player_state": player[1] if player else None,
        }
        if player and player[2]:
            out["overview"]["title"] = player[2]
    elif view == "media" and area == MEDIA_ID:
        resolved = resolve_media_area(model, snapshot.states, media_last)
        out["media"] = _media(snapshot, model["media"][resolved]["entity"] if resolved else None)
        if resolved:
            # The area it stands for: the knob finds model.media[area].sources (the input wheel) by it.
            out["media"]["area"] = resolved
            out["media"]["area_label"] = _area_label(snapshot, model, resolved)
    elif view == "media":
        out["media"] = _media(snapshot, model["media"].get(area, {}).get("entity"))
    elif view == "climate":
        out["climate"] = _climate(snapshot, area)
    elif view == "carousel":
        out["summary"] = _summary(snapshot, model, area)
    elif view == "light":
        out["light"] = _light(snapshot, model, area)
    return out
