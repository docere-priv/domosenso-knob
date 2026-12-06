"""The `values` variable of knob_set_values: what the current view of the knob shows right now.

Pure Python: nothing here imports Home Assistant.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from .const import (
    AIR_FALLING, AIR_LIMIT, COMFORT_LIMIT, HOME_ID, LAUNCHER_VIEW, MAX_SCREENS, SCREEN_IDS, SCREEN_VIEW, SOUND_VIEW, STRINGS)
from .model import GONE, EntityState, Snapshot, _Cuts, area_parts, climate_sensors, comfort_room, spl_offset

# The Screen values' cuts already warned about (values are built on every push: each cut warns once
# until it changes).
_screen_cuts_logged: set[str] = set()


def _percent(value: float) -> int:
    return max(0, min(100, round(value)))


def _number(state: EntityState | None) -> int | float | None:
    if state is None or state.state in GONE:
        return None
    try:
        number = float(state.state)
    except ValueError:
        return None
    if not math.isfinite(number):
        return None  # nan, inf: JSON has no such numbers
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


def _progress(snapshot: Snapshot, entity: str | None, now: datetime) -> dict:
    """The track's `position` and `duration` (whole seconds) for Now playing's bar, when the player
    reports both: the position as of `now` (Home Assistant's `media_position` is the one at
    `media_position_updated_at`; a playing track has moved on since). Nothing for a live stream, a
    player without them, or a stopped one."""
    state = snapshot.states.get(entity) if entity else None
    if state is None or state.state not in ("playing", "paused"):
        return {}
    attrs = state.attributes
    duration, position = attrs.get("media_duration"), attrs.get("media_position")
    if not all(isinstance(x, (int, float)) and math.isfinite(x) for x in (duration, position)) or duration <= 0:
        return {}
    if state.state == "playing":
        since = attrs.get("media_position_updated_at")
        if isinstance(since, str):
            try:
                since = datetime.fromisoformat(since)
            except ValueError:
                since = None
        if isinstance(since, datetime) and since.tzinfo is not None:
            position += max(0.0, (now - since).total_seconds())
    return {"position": round(max(0, min(duration, position))), "duration": round(duration)}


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


def _light(snapshot: Snapshot, entry: dict | None) -> dict:
    entry = entry or {}
    state = snapshot.states.get(entry.get("entity", ""))
    on = state is not None and state.state == "on"
    brightness = 0
    if on:
        raw = state.attributes.get("brightness")
        brightness = _percent(raw / 255 * 100) if isinstance(raw, (int, float)) else 100
    return {"on": on, "brightness": brightness, "scene": _latest_scene(snapshot, entry.get("scenes", [])) if on else None}


def _light_targets(snapshot: Snapshot, model: dict) -> dict:
    """The Light app's values: one `_light` per target of the model, in its order."""
    return {"targets": [_light(snapshot, t) for t in (model.get("light") or {}).get("targets", ())]}


def _reading(snapshot: Snapshot, section: str, key: str) -> int | float | None:
    """The first room of the home inputs whose `<section>.<key>` sensor has a number."""
    for room in snapshot.rooms:
        entity = (room.get(section) or {}).get(key)
        value = _number(snapshot.states.get(entity)) if entity else None
        if value is not None:
            return value
    return None


def _room_id(model: dict) -> str | None:
    return (model.get("room") or {}).get("id")


def _parts(snapshot: Snapshot, model: dict, area: str) -> tuple[str | None, dict | None, bool]:
    """(player, light entry, climate) of an area: the knob's room as its model has them, another
    room as model.area_parts finds them (Home summarises it; the model carries only its label)."""
    if area == _room_id(model):
        # The room's summary shows its first light target (the room's own light, else its first zone).
        first = next(iter((model.get("light") or {}).get("targets", ())), None)
        return ((model.get("media") or {}).get("entity"), first, bool(model["room"]["climate"]))
    parts = area_parts(snapshot, area)
    return (parts["player"], {"entity": parts["light"], "scenes": []} if parts["light"] else None,
            parts["climate"])


def _overview_player(snapshot: Snapshot, model: dict) -> tuple[str, str, str | None] | None:
    """(room label, state, title) of the first playing player, else of the first: the knob's room
    first, then Home's rooms. The player is named by its room: an entity's own name ("virtual
    audio") can mean nothing to the person holding the knob. The title only while playing or
    paused."""
    areas = ([model["room"]] if model.get("room") else []) + [e for e in model.get("home", ()) if e["id"] != HOME_ID]
    rooms = [(area["label"], player) for area in areas if (player := _parts(snapshot, model, area["id"])[0])]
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
    """A room's discreet summary: only what the room has. Temperature, humidity, the room's level
    and its air level from its Climate & air readings, its player's state (the title while playing
    or paused) and its light."""
    out: dict[str, Any] = {}
    player, light, climate_on = _parts(snapshot, model, area)
    if climate_on:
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
    if player:
        full = _media(snapshot, player)
        out["media"] = {"state": full["state"]}
        if full["state"] in ("playing", "paused") and full.get("title"):
            out["media"]["title"] = full["title"]
    if light:
        lamp = _light(snapshot, light)
        out["light"] = {"on": lamp["on"], **({"brightness": lamp["brightness"]} if lamp["on"] else {})}
    return out


def _overview(snapshot: Snapshot, model: dict) -> dict:
    """The home overview: the `_home` view's values, also carried by the launcher (its Home preview)."""
    player = _overview_player(snapshot, model)
    out = {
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
        out["title"] = player[2]
    return out


def _sound(snapshot: Snapshot, entry: dict | None, samples: Sequence[float]) -> dict:
    """The sound view: the level now, min, avg (the mean of the samples) and max of `samples` (the
    level's readings of the last 15 minutes, in dBFS), in dB SPL while the offset has a number, else
    in dBFS (the same rule as the model's unit: model.spl_offset); each rounded to 0.1, null without
    a number. `online`: the level sensor has a state."""
    entry = entry or {}
    level = snapshot.states.get(entry.get("entity", ""))
    found = spl_offset(snapshot, entry.get("offset"))
    offset = _number(snapshot.states.get(found)) if found else None
    shift = float(offset) if offset is not None else 0.0
    now = _number(level)

    def show(value: float | None) -> float | None:
        return round(value + shift, 1) if value is not None else None

    samples = [float(s) for s in samples if math.isfinite(s)]
    # A steady level makes no state change, so its reading can have left the window: the current
    # reading always counts (unless it is the window's last sample already).
    if now is not None and (not samples or samples[-1] != float(now)):
        samples.append(float(now))
    return {"now": show(float(now) if now is not None else None),
            "min": show(min(samples) if samples else None),
            "avg": show(sum(samples) / len(samples) if samples else None),
            "max": show(max(samples) if samples else None),
            "unit": "dB" if offset is not None else "dBFS",
            "online": level is not None and level.state not in GONE}


def _flag(value: Any) -> bool:
    """A contract flag: a template attribute may come as a bool or as its text."""
    if isinstance(value, str):
        return value.strip().lower() == "true"
    return value is True


def _screen(snapshot: Snapshot, entity: str | None, strings: Mapping[str, str] | None = None) -> dict:
    """The Screen app's values: the screen's state (one of SCREEN_IDS while it rotates, else off,
    controls, calendar; `unavailable` without it), `paused`, `pausable` (whether the screen on now
    can be paused; false without the attribute), `views` and its `screens`
    `[{id, label, icon}]` (cut to MAX_SCREENS; a known id labelled in the knob's language from
    `strings`, another by the sensor's label; labels cut to MAX_LABEL)."""
    state = snapshot.states.get(entity) if entity else None
    if state is None:
        return {"state": "unavailable", "paused": False, "pausable": False, "views": False, "screens": []}
    strings = strings or STRINGS["en"]
    cuts = _Cuts()
    listed = state.attributes.get("screens")
    out = []
    for item in listed if isinstance(listed, (list, tuple)) else ():
        if not isinstance(item, Mapping) or not isinstance(item.get("id"), str) or not item["id"]:
            continue
        sid = item["id"]
        label = strings.get(f"screen_{sid}") if sid in SCREEN_IDS else None
        label = label or item.get("label") or sid
        icon = item.get("icon")
        out.append({"id": sid, "label": cuts.label(str(label)), "icon": icon if isinstance(icon, str) else None})
    out = cuts.items(f"screens of {entity}", out, MAX_SCREENS)
    cuts.log(_screen_cuts_logged)
    return {"state": state.state, "paused": _flag(state.attributes.get("paused")),
            "pausable": _flag(state.attributes.get("pausable")), "views": _flag(state.attributes.get("views")), "screens": out}


def _screen_apps(snapshot: Snapshot, model: Mapping[str, Any]) -> list[dict]:
    """Every Screen app's values (amendment 26), in the model's order: `{entity, state, paused,
    pausable, views, pages}`, `pages` being amendment 24's `screens`."""
    out = []
    for app in model.get("screens", ()):
        one = _screen(snapshot, app["entity"], model.get("strings"))
        out.append({"entity": app["entity"], **{k: v for k, v in one.items() if k != "screens"},
                    "pages": one["screens"]})
    return out


def _add_screens(out: dict, snapshot: Snapshot, model: Mapping[str, Any]) -> None:
    """`screens`, and for one version amendment 24's `screen` (the first screen's values), which a
    knob not yet flashed reads."""
    apps = _screen_apps(snapshot, model)
    out["screens"] = apps
    first = apps[0] if apps else None
    out["screen"] = ({**{k: v for k, v in first.items() if k not in ("entity", "pages")}, "screens": first["pages"]}
                     if first else _screen(snapshot, None))


def build_values(snapshot: Snapshot, model: dict, area: str, view: str, *,
                 sound_samples: Sequence[float] = (), now: datetime | None = None) -> dict:
    """The values of one view: only the keys it needs, plus `overview` for the home entry.

    `sound_samples`: the room's level readings of the last 15 minutes (dBFS), for the sound view.
    `now`: the moment a playing track's position is given for (default: the clock).

    The room's `launcher` bundles its summary (the launcher's centre) with its player's and its
    light's values (the ring's live states), the parts it has. `media` and `light` are the room's
    own (light: one entry per target), and so are `screens` (the Screen apps', also in the launcher); `carousel` (a summary) and `climate` serve any area, Home's rooms included."""
    out: dict[str, Any] = {"area": area, "view": view}
    room = _room_id(model)
    if area == HOME_ID:
        out["overview"] = _overview(snapshot, model)
    elif view == LAUNCHER_VIEW and area == room:
        out["summary"] = _summary(snapshot, model, area)
        out["overview"] = _overview(snapshot, model)
        if "media" in model:
            out["media"] = _media(snapshot, model["media"]["entity"])
        if "light" in model:
            out["light"] = _light_targets(snapshot, model)
        if "screens" in model:
            _add_screens(out, snapshot, model)
    elif view == SCREEN_VIEW:
        # The Screen apps: the room's own screens only, all of them (the push serves whichever is open).
        _add_screens(out, snapshot, model if area == room else {})
    elif view in ("media", "now_playing"):
        # now_playing (the focus view of the Media app's Now playing subpage, after Controls) shows
        # what media shows.
        # Media follows the room's own player only.
        player = model["media"]["entity"] if area == room and "media" in model else None
        out["media"] = _media(snapshot, player)
        if view == "now_playing":  # its progress bar; the knob moves it on between pushes
            out["media"].update(_progress(snapshot, player, now or datetime.now(UTC)))
    elif view == SOUND_VIEW:
        # The Media app's Sound subpage: the room's own board only.
        out["sound"] = _sound(snapshot, model.get("sound") if area == room else None,
                              sound_samples if area == room else ())
        if area == room:
            # As the media view sends it: a volume turn on the Sound page starts from the player's
            # current volume.
            out["media"] = _media(snapshot, model["media"]["entity"] if "media" in model else None)
    elif view in ("climate", "air"):  # air: the Room app's second subpage (Air quality), same values
        out["climate"] = _climate(snapshot, area)
    elif view == "carousel":
        out["summary"] = _summary(snapshot, model, area)
    elif view == "light":
        out["light"] = _light_targets(snapshot, model) if area == room else {"targets": []}
    return out
