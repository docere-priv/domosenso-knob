"""The `values` variable of knob_set_values: what the current view of the knob shows right now.

Pure Python: nothing here imports Home Assistant.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .const import HOME_ID
from .model import GONE, EntityState, Snapshot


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


def _overview_player(snapshot: Snapshot, model: dict) -> tuple[str, str] | None:
    """(name, state) of the first playing player of the model, else of the first."""
    players = [entry["entity"] for area in model["carousel"] if (entry := model["media"].get(area["id"]))]
    states = [(p, snapshot.states[p]) for p in players if p in snapshot.states]
    pick = next((s for s in states if s[1].state == "playing"), states[0] if states else None)
    if pick is None:
        return None
    return (pick[1].attributes.get("friendly_name") or pick[0], pick[1].state)


def build_values(snapshot: Snapshot, model: dict, area: str, view: str) -> dict:
    """The values of one view: only the keys it needs, plus `overview` for the home entry."""
    out: dict[str, Any] = {"area": area, "view": view}
    if area == HOME_ID:
        player = _overview_player(snapshot, model)
        out["overview"] = {
            "temp": _reading(snapshot, "climate", "temperature"),
            "co2": _reading(snapshot, "air", "co2"),
            "aq": _reading(snapshot, "air", "score"),
            # `player` and `player_state` let the knob translate the state through the model's
            # strings; `playing` ("<name> · <state>", untranslated) stays for older firmware.
            "playing": f"{player[0]} · {player[1]}" if player else None,
            "player": player[0] if player else None,
            "player_state": player[1] if player else None,
        }
    elif view == "media":
        out["media"] = _media(snapshot, model["media"].get(area, {}).get("entity"))
    elif view == "light":
        out["light"] = _light(snapshot, model, area)
    return out
