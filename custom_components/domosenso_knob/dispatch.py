"""What a knob event means: `esphome.knob_input` -> the Home Assistant service calls to make.

Pure Python: nothing here imports Home Assistant. The coordinator makes the calls.

The event data is `{knob, area, view, kind, target, value}`; `area` is the knob's room for every
call (protocol v2: media, light and shortcuts are the room's own), so an event of another area,
`_home` or v1's `_media` calls nothing.
- `turn`: `value` is the absolute 0-100 after the knob's local step (views media and light; on
  light `target` is the light target's entity id);
- `tap`: `target` is play | next | prev (media) or `toggle:<entity>` (view light: on ->
  light.turn_off; off -> scene.turn_on of the target's `on_scene`, else light.turn_on);
- `hold`, `swipe`: local navigation, no call (except a swipe on view `screen`, below);
- `focus`: the new area and view, no call (the coordinator pushes values for it);
- `action`: `target` is a shortcut's entity id, a scene id of any light target or "source:<name>";
- view `screen` (the Screen apps, the model's `screens`; amendment 26): the target ends in
  `@<sensor>`, the screen it is for (one the model lists, else nothing); without it (a knob not yet
  flashed) the first screen. `action` `screen:<id>` -> the screen's
  `script.<prefix>_screen_show` with that screen (one of its `screens`), `tap` `play` -> its
  `_resume` while paused, else `_pause` while `pausable` (else nothing), `swipe` `left`/`right` -> its `_view_step` +1/-1 while the
  screen has `views`; only while the screen rotates (its state one of SCREEN_IDS or of its own `screens`).
"""
from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from .const import SCREEN_AT, SCREEN_IDS, SCREEN_PREFIX, SCREEN_VIEW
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


_SWIPE_STEPS = {"left": 1, "right": -1}


def _flag(value: Any) -> bool:
    """A contract flag: a template attribute may come as a bool or as its text."""
    if isinstance(value, str):
        return value.strip().lower() == "true"
    return value is True


def _screen_of(target: Any, model: Mapping[str, Any]) -> tuple[str | None, Any]:
    """The screen an event on view `screen` is for and its target without the suffix: `<what>@<sensor>`
    names one of the model's `screens` (another sensor: None); a target without `@` is for the first."""
    listed = [s["entity"] for s in model.get("screens", ()) if isinstance(s, Mapping)]
    if isinstance(target, str) and SCREEN_AT in target:
        what, _, entity = target.rpartition(SCREEN_AT)
        return (entity if entity in listed else None), what
    return (listed[0] if listed else None), target


def _screen(event: Mapping[str, Any], model: Mapping[str, Any], states) -> list[Call]:
    """The Screen app's calls: the screen's scripts, named by its sensor (`sensor.<prefix>_screen` ->
    `script.<prefix>_screen_show`, `_pause`, `_resume`, `_view_step`). Only while the screen rotates
    (its state one of SCREEN_IDS or of its own `screens`): off, in its controls, in its calendar or unavailable it calls
    nothing. Without `states` nothing either: the screen's own state decides every call."""
    entity, target = _screen_of(event.get("target"), model)
    if not entity or states is None or not entity.startswith("sensor.") or not entity.endswith("_screen"):
        return []
    state = states.get(entity)
    if state is None:
        return []
    # A running screen shows one of the Ramka's pages or one of the ids its own `screens` list (a
    # screen with views of its own, such as the media screen); off, controls, calendar never are.
    listed = state.attributes.get("screens")
    own = {s.get("id") for s in listed if isinstance(s, Mapping)} if isinstance(listed, (list, tuple)) else set()
    if state.state not in SCREEN_IDS and state.state not in own:
        return []
    prefix = entity[len("sensor."):-len("_screen")]
    kind = event.get("kind")
    if kind == "action":
        if not isinstance(target, str) or not target.startswith(SCREEN_PREFIX):
            return []
        wanted = target[len(SCREEN_PREFIX):]
        listed = state.attributes.get("screens")
        ids = {s.get("id") for s in listed if isinstance(s, Mapping)} if isinstance(listed, (list, tuple)) else set()
        if not wanted or wanted not in ids:
            return []
        return [("script", "turn_on", {"entity_id": f"script.{prefix}_screen_show", "variables": {"screen": wanted}})]
    if kind == "tap" and target == "play":
        if _flag(state.attributes.get("paused")):
            return [("script", "turn_on", {"entity_id": f"script.{prefix}_resume"})]
        # Not pausable (the music in takeover, or no attribute): the tap calls nothing.
        if not _flag(state.attributes.get("pausable")):
            return []
        return [("script", "turn_on", {"entity_id": f"script.{prefix}_pause"})]
    if kind == "swipe" and target in _SWIPE_STEPS and _flag(state.attributes.get("views")):
        return [("script", "turn_on", {"entity_id": f"script.{prefix}_view_step",
                                       "variables": {"step": _SWIPE_STEPS[target]}})]
    return []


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
    if view == SCREEN_VIEW and kind in ("action", "tap", "swipe"):
        return _screen(event, model, states)
    if kind == "action":
        return _action(event, model, states)
    if kind in ("turn", "tap") and view == "media":
        return _media(event, model, states)
    if kind in ("turn", "tap") and view == "light":
        return _light(event, model, states)
    return []
