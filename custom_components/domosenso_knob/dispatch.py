"""What a knob event means: `esphome.knob_input` -> the Home Assistant service calls to make.

Pure Python: nothing here imports Home Assistant. The coordinator makes the calls.

The event data is `{knob, area, view, kind, target, value}`; `area` is the knob's room for every
call (protocol v2: media, light and shortcuts are the room's own), so an event of another area,
`_home` or v1's `_media` calls nothing.
- `turn`: `value` is the absolute 0-100 after the knob's local step (views media and light; on
  light `target` is the light target's entity id);
- `tap`: `target` is play | next | prev | enter (media) or `toggle:<entity>` (view light: off ->
  light.turn_off; on -> scene.turn_on of the target's `on_scene`, else light.turn_on);
- `hold`, `swipe`: local navigation, no call;
- `focus`: the new area and view, no call (the coordinator pushes values for it);
- `action`: `target` is a shortcut's entity id, a scene id of any light target or "source:<name>".
"""
from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from .model import GONE, EntityState, KnobSettings

_LOGGER = logging.getLogger(__name__)

Call = tuple[str, str, dict]

_TAPS = {"play": "media_play_pause", "next": "media_next_track", "prev": "media_previous_track"}
# A quick action is a shortcut to the home's own automations, scripts, scenes or buttons:
# domain -> (service, extra data).
_ACTION_SERVICES: dict[str, tuple[str, dict]] = {
    "script": ("turn_on", {}),
    "scene": ("turn_on", {}),
    "button": ("press", {}),
    "input_button": ("press", {}),
    # The automation's own conditions still apply.
    "automation": ("trigger", {"skip_condition": False}),
}
SOURCE_PREFIX = "source:"
TOGGLE_PREFIX = "toggle:"


def _percent(value: Any) -> int | None:
    """The event's value clamped to 0-100; ESPHome sends event data as strings."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN
        return None
    return max(0, min(100, round(number)))


def _state(states: Mapping[str, EntityState] | None, entity: str) -> str | None:
    """The entity's state, or None when the caller gave no states (taken as available)."""
    if states is None:
        return None
    found = states.get(entity)
    return found.state if found is not None else "unavailable"


def _media(event: Mapping[str, Any], model: Mapping[str, Any], states) -> list[Call]:
    entry = model.get("media")
    if not entry:
        return []
    player = entry["entity"]
    state = _state(states, player)
    kind, target = event.get("kind"), event.get("target")
    if state in GONE:
        return []
    if kind == "turn":
        level = _percent(event.get("value"))
        # An off player has no volume to set: the arc is greyed, the turn calls nothing.
        if level is None or state == "off":
            return []
        return [("media_player", "volume_set", {"entity_id": player, "volume_level": level / 100})]
    if kind == "tap" and target in _TAPS:
        if state == "off":
            return [("media_player", "turn_on", {"entity_id": player})] if target == "play" else []
        return [("media_player", _TAPS[target], {"entity_id": player})]
    return []


def _target(model: Mapping[str, Any], entity: Any) -> Mapping[str, Any] | None:
    """The model's light target with this entity id, None for one the model does not offer."""
    return next((t for t in (model.get("light") or {}).get("targets", ()) if t["entity"] == entity), None)


def _light(event: Mapping[str, Any], model: Mapping[str, Any], states) -> list[Call]:
    kind, target = event.get("kind"), event.get("target")
    if kind == "tap":
        if not isinstance(target, str) or not target.startswith(TOGGLE_PREFIX):
            return []
        entry = _target(model, target[len(TOGGLE_PREFIX):])
    elif kind == "turn":
        entry = _target(model, target)
    else:
        return []
    if entry is None:
        return []
    lamp = entry["entity"]
    state = _state(states, lamp)
    if state in GONE:
        return []
    if kind == "tap":
        if state != "off":
            return [("light", "turn_off", {"entity_id": lamp})]
        # On like the Hue remote: the target's scene for "on" (its smart scene), while it is
        # available; else turned on without a brightness, so the light's last state returns.
        # A scene's state is the time it was last activated: `unknown` (never since the start) is
        # a scene to activate; only `unavailable` (or gone) is not.
        scene = entry.get("on_scene")
        if scene and _state(states, scene) != "unavailable":
            return [("scene", "turn_on", {"entity_id": scene})]
        return [("light", "turn_on", {"entity_id": lamp})]
    level = _percent(event.get("value"))
    if level is None:
        return []
    if level == 0:
        return [("light", "turn_off", {"entity_id": lamp})]
    group = _group_turn(states, lamp, level)
    if group is not None:
        return group
    return [("light", "turn_on", {"entity_id": lamp, "brightness_pct": level})]


def _brightness_pct(state: EntityState | None) -> int | None:
    raw = state.attributes.get("brightness") if state is not None else None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return max(0, min(100, round(raw / 255 * 100)))


def _group_turn(states, lamp: str, level: int) -> list[Call] | None:
    """A turn on a light group that is on (a Hue room group, `entity_id` lists its members): change
    only the members that are on, by the same step, so a scene's ratios stay (light.turn_on on the
    group would set every member, off ones too, to one level). The step is the knob's level minus
    the group's brightness (Home Assistant's group brightness is the mean of its members that are
    on); each target is kept within 1-100. An off member is never turned on. Members with the same
    target share one call. None: not a group that is on, or nothing to step from (the caller turns
    the light on at the level, as for a single light)."""
    if states is None:
        return None
    group = states.get(lamp)
    members = group.attributes.get("entity_id") if group is not None else None
    if group is None or group.state != "on" or not isinstance(members, (list, tuple)):
        return None
    on = [(m, _brightness_pct(states.get(m))) for m in members
          if isinstance(m, str) and m != lamp and states.get(m) is not None and states.get(m).state == "on"]
    on = [(m, p) for m, p in on if p is not None]
    if not on:
        return None
    current = _brightness_pct(group)
    if current is None:
        current = round(sum(p for _, p in on) / len(on))
    delta = level - current
    targets: dict[int, list[str]] = {}
    for member, member_pct in on:
        targets.setdefault(max(1, min(100, member_pct + delta)), []).append(member)
    return [("light", "turn_on", {"entity_id": ids[0] if len(ids) == 1 else ids, "brightness_pct": target})
            for target, ids in targets.items()]


def _action(event: Mapping[str, Any], model: Mapping[str, Any], states) -> list[Call]:
    target = event.get("target")
    if not isinstance(target, str) or not target:
        return []
    if target.startswith(SOURCE_PREFIX):
        entry = model.get("media")
        source = target[len(SOURCE_PREFIX):]
        if not entry or source not in entry.get("sources", ()) or _state(states, entry["entity"]) in GONE:
            return []
        return [("media_player", "select_source", {"entity_id": entry["entity"], "source": source})]
    # Only what the model offered: a scene of one of the light targets, or a shortcut.
    offered = {s["id"] for t in (model.get("light") or {}).get("targets", ()) for s in t["scenes"]}
    offered.update(a["id"] for a in model.get("shortcuts", ()))
    domain = target.split(".", 1)[0]
    if target not in offered or domain not in _ACTION_SERVICES:
        _LOGGER.debug("Knob action %r is not offered by the model; nothing called", target)
        return []
    service, extra = _ACTION_SERVICES[domain]
    return [(domain, service, {"entity_id": target, **extra})]


def event_to_calls(event: Mapping[str, Any], model: Mapping[str, Any], settings: KnobSettings, *,
                   states: Mapping[str, EntityState] | None = None) -> list[Call]:
    """The (domain, service, data) calls a knob event means; [] for local navigation.

    `states` (entity id -> state), when given, keeps calls away from a player or light that is
    unavailable (and volume turns away from a player that is off). `settings` is part of the
    interface for later views; the prototype's mapping does not depend on it.
    """
    room = (model.get("room") or {}).get("id")
    if room is None or event.get("area") != room:
        return []
    kind, view = event.get("kind"), event.get("view")
    if kind == "action":
        return _action(event, model, states)
    if kind in ("turn", "tap") and view == "media":
        return _media(event, model, states)
    if kind in ("turn", "tap") and view == "light":
        return _light(event, model, states)
    return []
