"""KnobCoordinator: one config entry, one ESPHome knob.

It fills a Snapshot from Home Assistant's registries and states, keeps the model of the knob's
room (its device's area: knob_area), and pushes
`set_model`, `set_settings` and `set_values` to the knob; it turns the knob's events into service
calls (dispatch.py).

Connection: the knob says `hello` on every Home Assistant connection (after a reboot, a Wi-Fi-off
wake or a dropped connection); each hello marks it connected and sends set_model, set_settings,
then set_values for the start view, even when it already counted as connected. The fallback: the
knob counts as connected while any of its own ESPHome entities is available, and each change from
not connected to connected sends the same. (A knob with deep sleep stays available in HA's ESPHome
integration across a disconnect, so for it only the hello shows a reconnect.)
When the actions are not registered yet (right after a Home Assistant start) it waits for
`set_model` to be registered.
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import math
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_SERVICE_REGISTERED, STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import CoreState, Event, HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.util import dt as dt_util

from .const import (
    ACTION_SET_MODEL, ACTION_SET_SCREEN, ACTION_SET_SETTINGS, ACTION_SET_VALUES, AUDIO_LEVEL_NAME,
    AUDIO_LEVEL_UNIQUE_SUFFIX, AUDIO_MANUFACTURER, AUDIO_MODELS, CONF_DEVICE_ID, CONF_ROOMS, HELLO_DEBOUNCE_S,
    KIND_HELLO, SOUND_PUSH_S,
    SOUND_VIEW, SOUND_WINDOW_S, AIR_LIMIT, COMFORT_LIMIT, DEBOUNCE_S, DOMAIN, EVENT_INPUT, HOME_ID, HOME_VIEW, LAUNCHER_VIEW, OPT_ACTIVE_LEVEL,
    OPT_BRIGHTNESS_STEP, OPT_DIM_AFTER, OPT_DIM_LEVEL, OPT_OFF_AFTER, OPT_START_VIEW, OPT_VOLUME_STEP,
    KIND_SCREEN, OPT_SCREEN, OPT_WIFI_OFF_AFTER, POCKET_STORE_KEY, RADAR_AWAY_S, PROTOCOL_VERSION, ROOMS_ATTRIBUTE,
    ROOMS_ENTITY, SCREEN_AUTO, SCREEN_NONE, SCREEN_VIEW, START_LAST, START_LAUNCHER, START_SCREEN_PREFIX, START_VIEWS,
    OPT_SCREENS_OFF)
from .dispatch import event_to_calls
from .model import (
    GONE, Area, EntityState, KnobSettings, QuickAction, Snapshot, area_name, area_parts, area_player, area_scenes,
    build_model, chosen_light, climate_sensors, comfort_room, group_scenes, ordered_area_ids, screens,
    smart_scene, sound_sensors, target_scenes)
from .store import ACTION_DOMAINS, DEFAULTS, KnobStore, resolve, store_entities
from .values import build_values

_LOGGER = logging.getLogger(__name__)

ESPHOME = "esphome"


# --- settings in the config entry's options ----------------------------------------------------


def actions_from_store(data: Mapping[str, Any]) -> tuple[QuickAction, ...]:
    """The store's quick actions: the apartment's, then each area's (with its area)."""
    def one(a: Mapping[str, Any], area: str | None) -> QuickAction:
        return QuickAction(entity_id=a["entity_id"], label=a["label"], icon=a.get("icon"),
                           confirm=bool(a.get("confirm")), area=area)
    out = [one(a, None) for a in data.get("home_actions", ())]
    for area_id, area in data.get("areas", {}).items():
        out.extend(one(a, area_id) for a in area.get("actions", ()))
    return tuple(out)


def settings_from_options(options: Mapping[str, Any], store: Mapping[str, Any] | None = None) -> KnobSettings:
    """The settings the knob gets: the number and select settings from the entry's options, the
    quick actions from the store."""
    defaults = KnobSettings()
    actions = actions_from_store(store or DEFAULTS)
    return replace(
        defaults,
        dim_after_s=int(options.get(OPT_DIM_AFTER, defaults.dim_after_s)),
        off_after_s=int(options.get(OPT_OFF_AFTER, defaults.off_after_s)),
        wifi_off_after_min=int(options.get(OPT_WIFI_OFF_AFTER, defaults.wifi_off_after_min)),
        dim_level=int(options.get(OPT_DIM_LEVEL, defaults.dim_level)),
        active_level=int(options.get(OPT_ACTIVE_LEVEL, defaults.active_level)),
        start_view=read_start_view(options.get(OPT_START_VIEW, defaults.start_view)),
        volume_step=int(options.get(OPT_VOLUME_STEP, defaults.volume_step)),
        brightness_step=int(options.get(OPT_BRIGHTNESS_STEP, defaults.brightness_step)),
        actions=actions,
        screens_off=read_screens_off(options.get(OPT_SCREENS_OFF)))


def read_screens_off(value: Any) -> tuple[str, ...]:
    """The stored `screens_off` option: the sensors' ids switched off; anything else is none off."""
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(dict.fromkeys(v for v in value if isinstance(v, str) and v.startswith("sensor.")))


def migrate_screen_option(options: Mapping[str, Any], candidates: set[str]) -> dict | None:
    """Amendment 24's `screen` option as amendment 26's `screens_off`, once (None: nothing to do).
    `candidates`: every `sensor.*_screen` Home Assistant has a state or a registry entry for (at a
    start the states may not be there yet; the registry is). `none` -> all of them off; a chosen
    sensor -> the others off; `auto` (or anything else) -> none off."""
    if OPT_SCREEN not in options:
        return None
    old = options[OPT_SCREEN]
    off = set(read_screens_off(options.get(OPT_SCREENS_OFF)))
    if old == SCREEN_NONE:
        off |= candidates
    elif isinstance(old, str) and old.startswith("sensor.") and old != SCREEN_AUTO:
        off |= candidates - {old}
    out = {k: v for k, v in options.items() if k != OPT_SCREEN}
    out[OPT_SCREENS_OFF] = sorted(off)
    return out


def settings_payload(settings: KnobSettings) -> dict:
    """The `settings` variable of knob_set_settings (the quick actions travel in the model)."""
    return {
        "v": PROTOCOL_VERSION,
        "dim_after_s": settings.dim_after_s,
        "off_after_s": settings.off_after_s,
        "wifi_off_after_min": settings.wifi_off_after_min,
        "dim_level": settings.dim_level,
        "active_level": settings.active_level,
        "start_view": settings.start_view,
        "volume_step": settings.volume_step,
        "brightness_step": settings.brightness_step,
    }


# --- the snapshot adapter ----------------------------------------------------------------------


class _States(Mapping[str, EntityState]):
    """Home Assistant's states as the core's EntityState, read on demand."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass

    def __getitem__(self, entity_id: str) -> EntityState:
        state = self._hass.states.get(entity_id)
        if state is None:
            raise KeyError(entity_id)
        return EntityState(state.state, state.attributes)

    def __contains__(self, entity_id: object) -> bool:
        return isinstance(entity_id, str) and self._hass.states.get(entity_id) is not None

    def __iter__(self) -> Iterator[str]:
        return iter(self._hass.states.async_entity_ids())

    def __len__(self) -> int:
        return self._hass.states.async_entity_ids_count()


def _esphome_node(hass: HomeAssistant, device: dr.DeviceEntry) -> str | None:
    """The ESPHome hostname of a device (its ESPHome config entry's device_name)."""
    for entry_id in device.config_entries:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is not None and entry.domain == ESPHOME and entry.data.get("device_name"):
            return str(entry.data["device_name"])
    return None


def audio_boards(hass: HomeAssistant) -> dict[str, list[dict]]:
    """area id -> the audio-sensor boards in it: the ESPHome devices of the audio-sensor projects
    (manufacturer domosenso, model audio-sensor or audio-sensor-pdm) placed in an area and not
    disabled, each with its Sound level sensor (by its firmware name, else by its unique id's end;
    None when it has none enabled) and its hostname. In device registry order."""
    entities = er.async_get(hass)
    out: dict[str, list[dict]] = {}
    for device in dr.async_get(hass).devices:  # iterated: the mapping use is deprecated
        if (device.manufacturer != AUDIO_MANUFACTURER or device.model not in AUDIO_MODELS or not device.area_id
                or device.disabled_by):
            continue
        sensors = [e for e in er.async_entries_for_device(entities, device.id)
                   if e.platform == ESPHOME and e.domain == "sensor" and not e.disabled_by]
        level = next((e.entity_id for e in sensors if e.original_name == AUDIO_LEVEL_NAME),
                     next((e.entity_id for e in sensors if e.unique_id.endswith(AUDIO_LEVEL_UNIQUE_SUFFIX)), None))
        out.setdefault(device.area_id, []).append({"level": level, "node": _esphome_node(hass, device)})
    return out


class SoundWindow:
    """The level's readings (dBFS) of the last SOUND_WINDOW_S seconds, in time order, one per
    instant, for one sensor: live state changes plus the recorder's history (seed). Readings older
    than the span before the newest are dropped as they come in, so the window stays bounded while
    nobody reads it."""

    def __init__(self, entity: str | None = None, span_s: float = SOUND_WINDOW_S) -> None:
        self.entity = entity
        self.seeded = False  # the recorder's history has been merged (it had readings)
        self._span = timedelta(seconds=span_s)
        self._samples: deque[tuple[datetime, float]] = deque()

    def __len__(self) -> int:
        return len(self._samples)

    def add(self, when: datetime, value: float) -> None:
        samples = self._samples
        if samples and when < samples[-1][0] - self._span:
            return  # already outside the window
        # In time order: a live reading goes at the end; an older one (history) walks back.
        index = len(samples)
        while index and samples[index - 1][0] > when:
            index -= 1
        if index and samples[index - 1][0] == when:
            return
        samples.insert(index, (when, value))
        self._drop_before(samples[-1][0] - self._span)

    def seed(self, readings: Iterable[tuple[datetime, float]]) -> None:
        """Merge readings from the history."""
        for when, value in sorted(readings, key=lambda r: r[0]):
            self.add(when, value)

    def _drop_before(self, start: datetime) -> None:
        while self._samples and self._samples[0][0] < start:
            self._samples.popleft()

    def values(self, now: datetime) -> list[float]:
        """The readings within the window that ends at `now`."""
        self._drop_before(now - self._span)
        return [value for when, value in self._samples if when <= now]


def _reading(state: Any) -> float | None:
    """A level state's number, None for unavailable, unknown, text, or not finite (nan, inf: JSON
    has no such numbers)."""
    if state is None or state.state in GONE:
        return None
    try:
        value = float(state.state)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def recorder_history(hass: HomeAssistant, entity_id: str, start: datetime) -> list[tuple[datetime, float]]:
    """The recorder's readings of `entity_id` since `start`; [] without a recorder. Blocking (a
    database read): runs in an executor job."""
    try:
        from homeassistant.components.recorder import history  # noqa: PLC0415
        from homeassistant.helpers.recorder import get_instance  # noqa: PLC0415

        get_instance(hass)  # KeyError without a recorder
        found = history.state_changes_during_period(hass, start, None, entity_id, no_attributes=True,
                                                    include_start_time_state=False)
    except Exception as err:  # noqa: BLE001 - no recorder, a recorder error: an empty start
        _LOGGER.debug("Knob: no recorder history for %s: %s", entity_id, err)
        return []
    return [(state.last_updated, value) for state in found.get(entity_id, ())
            if (value := _reading(state)) is not None]


def snapshot_from_hass(hass: HomeAssistant, rooms: tuple, store: Mapping[str, Any] | None,
                       settings: Mapping[str, Any] | None = None) -> Snapshot:
    """The Snapshot the core needs: shown entities by area, as Pocket's home-model.js places them
    (`shown` and `areaOfEntity`): not hidden, not disabled, no entity category; the entity's own
    area, else its device's, unless the device is disabled."""
    devices = dr.async_get(hass)
    by_area: dict[str, list[str]] = {}
    # The lights' and scenes' devices, hidden ones too: a Hue group's light and its scenes share one.
    entity_devices: dict[str, str] = {}
    for entry in er.async_get(hass).entities.values():
        if entry.device_id and entry.domain in ("light", "scene") and not entry.disabled_by:
            entity_devices[entry.entity_id] = entry.device_id
        if entry.hidden_by or entry.disabled_by or entry.entity_category:
            continue
        device = devices.async_get(entry.device_id) if entry.device_id else None
        if device is not None and device.disabled_by:
            continue
        area = entry.area_id or (device.area_id if device else None)
        if area:
            by_area.setdefault(area, []).append(entry.entity_id)
    areas = tuple(Area(a.id, a.name) for a in ar.async_get(hass).async_list_areas())
    return Snapshot(areas=areas, entities_by_area={k: tuple(v) for k, v in by_area.items()},
                    states=_States(hass), rooms=tuple(rooms), store=store, settings=settings,
                    audio_boards={k: tuple(v) for k, v in audio_boards(hass).items()},
                    entity_devices=entity_devices)


def model_entities(model: Mapping[str, Any]) -> set[str]:
    """The entities of the knob's room the knob shows or offers (Home's rooms: KnobCoordinator._home_entities)."""
    out: set[str] = set()
    if model.get("media"):
        out.add(model["media"]["entity"])
    if (model.get("sound") or {}).get("offset"):
        # The level itself is followed apart (KnobCoordinator._track_sound): it changes every second.
        out.add(model["sound"]["offset"])
    for target in (model.get("light") or {}).get("targets", ()):
        out.add(target["entity"])
        out.update(s["id"] for s in target["scenes"])
        if target.get("on_scene"):
            out.add(target["on_scene"])
    out.update(a["id"] for a in model.get("shortcuts", ()))
    out.update(s["entity"] for s in model.get("screens", ()))
    return out


def rooms_from_attribute(value: Any) -> tuple[Mapping[str, Any], ...] | None:
    """The rooms list of sensor.knob_home_rooms, or None when it is not one: a list of mappings,
    each with a string `id` and, if it has one, a string `area` (the rest is read leniently by
    the model)."""
    if not isinstance(value, (list, tuple)):
        return None
    if not all(isinstance(r, Mapping) and isinstance(r.get("id"), str) and r["id"]
               and isinstance(r.get("area", ""), str) for r in value):
        return None
    return tuple(value)


def room_sensors(rooms: tuple[Mapping[str, Any], ...]) -> set[str]:
    """The rooms' climate and air sensors, which the overview shows."""
    out: set[str] = set()
    for room in rooms:
        for section in ("climate", "air"):
            values = room.get(section)
            if isinstance(values, Mapping):
                out.update(v for v in values.values() if isinstance(v, str) and "." in v)
    return out


# The attributes the model reads (sources, scene and area labels, light groups, a screen's contract,
# label and area); a change of any
# other attribute changes only the values.
MODEL_ATTRIBUTES = ("source_list", "supported_features", "friendly_name", "entity_id", "is_hue_group",
                    "hue_type", "group_name", "group_type", "screen_contract", "label", "area")


def changes_model(old: Any, new: Any) -> bool:
    """Whether a state change of a model entity can change the model: the entity appears or goes,
    turns unavailable or back, or changes an attribute the model reads. A volume, a brightness or
    a track changes only the values."""
    if old is None or new is None:
        return True
    if (old.state in GONE) != (new.state in GONE):
        return True
    return any(old.attributes.get(a) != new.attributes.get(a) for a in MODEL_ATTRIBUTES)


def start_view_options(model: Mapping[str, Any]) -> list[str]:
    """Last used, the launcher, then the apps the model has in the ring's order, the Room app (a ring
    entry) when the room has Climate & air readings, after Light."""
    apps = model.get("apps", ())
    options = [START_LAST, START_LAUNCHER, *(f"app:{app}" for app in apps if app not in ("screen", "home"))]
    if (model.get("room") or {}).get("climate"):
        options.append("app:room")
    if "screen" in apps:
        options.extend(f"{START_SCREEN_PREFIX}{s['entity']}" for s in model.get("screens", ()))
    if "home" in apps:
        options.append("app:home")
    return options


def read_start_view(value: Any) -> str:
    """A stored start view as protocol v2 reads it: one of START_VIEWS, else `last` (v1's `_home`,
    `mode:*` and `<area>/<view>` included). An app the room lacks now stays: the knob opens the
    launcher instead."""
    if isinstance(value, str) and value.startswith(START_SCREEN_PREFIX) and value.endswith("_screen") \
            and value[len(START_SCREEN_PREFIX):].startswith("sensor."):
        return value
    return value if isinstance(value, str) and value in START_VIEWS else START_LAST


# --- the coordinator ---------------------------------------------------------------------------


class KnobCoordinator:
    """Owns one config entry and one ESPHome knob device."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.device_id: str = entry.data[CONF_DEVICE_ID]
        self.knob_store = KnobStore(hass, entry.entry_id)
        # The per-room settings as stored (the owner's choices), and as the model uses them (gone
        # entities back to their defaults, store.resolve). Task 3's build_model reads store_view.
        self.store_data: dict = copy.deepcopy(DEFAULTS)
        self.store_view: dict = copy.deepcopy(DEFAULTS)
        self._gone_warned: set[str] = set()
        self.settings = settings_from_options(entry.options, self.store_data)
        self.model: dict = {}
        self.connected = False
        self._focus: tuple[str, str] = (HOME_ID, HOME_VIEW)
        self._waiting_for_actions = False
        self._last_hello: float | None = None  # the loop time of the last hello acted on
        self._store: Mapping[str, Any] | None = None
        self._store_failure_logged = False
        self._store_subscribed = False
        self._logged_cuts: set[str] = set()
        self._rooms_source: str | None = None  # firmware-limit cuts already warned about
        self._push_failure_logged = False
        # The values payload the knob has (None: unknown, the next push goes out). Cleared on
        # connect, on a focus event and with each model, so an equal push is skipped only while
        # the knob still shows it.
        self._last_values: dict | None = None
        # A model entity changed in a way that can change the model (changes_model): the next
        # values push rebuilds the model first.
        self._model_dirty = False
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], None]] = []
        self._unsub_models: Callable[[], None] | None = None
        self._unsub_own: Callable[[], None] | None = None
        self._unsub_radar: Callable[[], None] | None = None
        self._watched_radar: str | None = None
        self._radar_off_timer: Callable[[], None] | None = None  # the delayed screen off
        self._radar_off_since: datetime | None = None  # the last real on -> off, while it lasts
        self._screen_off = False  # the knob's screen is off (its `screen` event): no Sound pushes
        self._watched_model: set[str] = set()
        self._watched_own: set[str] = set()
        # The knob's room's sound level: its rolling window, and its own listener.
        self._sound = SoundWindow()
        self._unsub_sound: Callable[[], None] | None = None
        self._sound_unit_entities: set[str] = set()  # the room's board's offset sensor
        self._seeding = False  # a recorder read is under way
        self._send_lock = asyncio.Lock()
        self._values_debouncer = Debouncer(hass, _LOGGER, cooldown=DEBOUNCE_S, immediate=False,
                                           function=self._async_push_values)
        self._model_debouncer = Debouncer(hass, _LOGGER, cooldown=DEBOUNCE_S, immediate=False,
                                          function=self._async_refresh_model)
        # The sound view: the first change goes out at once, then at most one per SOUND_PUSH_S.
        self._sound_debouncer = Debouncer(hass, _LOGGER, cooldown=SOUND_PUSH_S, immediate=True,
                                          function=self._async_push_values)

    def _task(self, coro, name: str) -> None:
        """A task owned by the config entry, so it is cancelled when the entry unloads."""
        self.entry.async_create_background_task(self.hass, coro, f"{DOMAIN} {self.device_id} {name}")

    # -- the device --

    @property
    def device(self) -> dr.DeviceEntry | None:
        return dr.async_get(self.hass).async_get(self.device_id)

    @property
    def node(self) -> str | None:
        """The device's node name as HA's ESPHome integration names its actions ("-" -> "_")."""
        device = self.device
        if device is None:
            return None
        for entry_id in device.config_entries:
            entry = self.hass.config_entries.async_get_entry(entry_id)
            if entry is not None and entry.domain == ESPHOME and entry.data.get("device_name"):
                return str(entry.data["device_name"]).replace("-", "_")
        return None

    def _action(self, suffix: str) -> str | None:
        node = self.node
        return f"{node}_{suffix}" if node else None

    def knob_area(self) -> str | None:
        """The knob's room: its device's area in Home Assistant, None when it has none."""
        device = self.device
        return device.area_id if device is not None and device.area_id else None

    # -- life cycle --

    async def async_start(self) -> None:
        self.store_data = await self.knob_store.async_load()
        self.settings = settings_from_options(self.entry.options, self.store_data)
        self._store = await self._async_load_store()
        self.model = self._build_model()
        hass = self.hass
        self._unsubs += [
            hass.bus.async_listen(EVENT_INPUT, self._on_input),
            hass.bus.async_listen(ar.EVENT_AREA_REGISTRY_UPDATED, self._on_registry),
            hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._on_registry),
            hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, self._on_registry),
            hass.bus.async_listen(EVENT_SERVICE_REGISTERED, self._on_service_registered),
        ]
        self._track_model()
        self._track_own()
        self._track_radar()
        self._update_connected()

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        for unsub in (self._unsub_models, self._unsub_own, self._unsub_radar, self._unsub_sound):
            if unsub:
                unsub()
        self._unsub_models = self._unsub_own = self._unsub_radar = self._unsub_sound = None
        self._cancel_radar_off()
        self._values_debouncer.async_shutdown()
        self._model_debouncer.async_shutdown()
        self._sound_debouncer.async_shutdown()

    @callback
    def async_add_listener(self, update: Callable[[], None]) -> Callable[[], None]:
        """Entities register here to redraw after a model or settings change."""
        self._listeners.append(update)
        return lambda: self._listeners.remove(update)

    def _notify(self) -> None:
        for update in list(self._listeners):
            update()

    # -- Pocket's home store --

    async def _async_load_store(self) -> Mapping[str, Any] | None:
        """Pocket's home store from the frontend's system data, or None.

        Uses homeassistant.components.frontend.storage.async_system_store: the store behind the
        `frontend/get_system_data` websocket command. It is not a documented API for integrations.
        """
        try:
            from homeassistant.components.frontend.storage import async_system_store  # noqa: PLC0415

            store = await async_system_store(self.hass)
            if not self._store_subscribed:
                self._store_subscribed = True
                self._unsubs.append(store.async_subscribe(POCKET_STORE_KEY, self._on_store))
            data = store.data.get(POCKET_STORE_KEY)
            return data if isinstance(data, Mapping) else None
        except Exception as err:  # noqa: BLE001 - any failure means: no store
            if not self._store_failure_logged:
                self._store_failure_logged = True
                _LOGGER.info("Pocket's home store (%s) could not be read, the knob uses none: %s",
                             POCKET_STORE_KEY, err)
            return None

    @callback
    def _on_store(self) -> None:
        self._task(self._async_reload_store(), "reload store")

    async def _async_reload_store(self) -> None:
        self._store = await self._async_load_store()
        self._model_debouncer.async_schedule_call()

    # -- model --

    def _rooms(self) -> tuple[Mapping[str, Any], ...]:
        """The home inputs' rooms: from sensor.knob_home_rooms when it exists and is valid, else
        from the config entry, else none. Each change of source is logged once at info."""
        state = self.hass.states.get(ROOMS_ENTITY)
        rooms = rooms_from_attribute(state.attributes.get(ROOMS_ATTRIBUTE)) if state is not None else None
        if rooms is not None:
            source, note = "sensor", f"rooms from {ROOMS_ENTITY} ({len(rooms)})"
        else:
            rooms = tuple(self.entry.options.get(CONF_ROOMS) or self.entry.data.get(CONF_ROOMS) or ())
            fallback = "the config entry" if rooms else "none (Home Assistant's areas only)"
            if state is None:
                source, note = "missing", f"{ROOMS_ENTITY} not found; rooms from {fallback}"
            else:
                source, note = "invalid", f"{ROOMS_ENTITY} attribute `rooms` is not valid; rooms from {fallback}"
        if source != self._rooms_source:
            self._rooms_source = source
            _LOGGER.info("Knob: %s", note)
        return rooms

    def _snapshot(self) -> Snapshot:
        return snapshot_from_hass(self.hass, self._rooms(), self._store, self.store_view)

    def _lang(self) -> str:
        return (self.hass.config.language or "en").split("-")[0]

    def _build_model(self) -> dict:
        self.store_view = resolve(self.store_data, self._entity_exists, self._gone_warned,
                                  lambda note: _LOGGER.warning("Knob settings: %s", note),
                                  unavailable=self._entity_unavailable,
                                  # Until Home Assistant has started (EVENT_HOMEASSISTANT_STARTED),
                                  # players may not have their state yet.
                                  quiet_unavailable=self.hass.state is not CoreState.running)
        return build_model(self._snapshot(), self.settings, self._lang(), room=self.knob_area(),
                           logged_cuts=self._logged_cuts)

    def _entity_exists(self, entity_id: str) -> bool:
        """Gone means: no state and not in the entity registry. At a Home Assistant start an
        entity is registered before its integration sets its state; that is not gone yet (the model
        uses the default until the state arrives, and the state change rebuilds it)."""
        return self.hass.states.get(entity_id) is not None or er.async_get(self.hass).async_get(entity_id) is not None

    def _entity_unavailable(self, entity_id: str) -> bool:
        state = self.hass.states.get(entity_id)
        return state is None or state.state in GONE

    def start_view_options(self) -> list[str]:
        return start_view_options(self.model)

    def found_screens(self) -> list[dict]:
        """The screens Home Assistant has with the contract (`{entity, label, area, component}`):
        one switch each (switch.py)."""
        return screens(self._snapshot())

    def screen_on(self, entity: str) -> bool:
        return entity not in self.settings.screens_off

    async def async_set_screen_on(self, entity: str, on: bool) -> None:
        """Switch one screen's app on or off (amendment 26)."""
        off = [e for e in self.settings.screens_off if e != entity] + ([] if on else [entity])
        await self.async_update_settings(**{OPT_SCREENS_OFF: sorted(off)})

    def _screen_entities(self) -> set[str]:
        """The sensors that can be a Screen app: every `sensor.*_screen` Home Assistant has a state or
        a registry entry for, so a screen that appears (a Home Assistant start: registered first, its
        state later) or goes is noticed (_on_model_state), and its switch with it."""
        ids = set(self.hass.states.async_entity_ids("sensor")) | set(er.async_get(self.hass).entities)
        return {e for e in ids if e.startswith("sensor.") and e.endswith("_screen")}

    def _set_model(self, model: dict) -> bool:
        """Keep a new model; True when it differs from the one the knob has."""
        if model == self.model:
            return False
        self.model = model
        self._track_model()
        self._notify()
        return True

    # -- tracking --

    def _track_model(self) -> None:
        # The rooms sensor changes the model; the rooms' sensors change the overview.
        # The settings' own entities: a gone override or action that comes back changes the model.
        self._track_sound()
        radar = self.store_data["radar"]["entity_id"]
        wanted = (model_entities(self.model) | {ROOMS_ENTITY} | room_sensors(self._rooms())
                  | (store_entities(self.store_data) - {radar}) | self._home_entities()
                  | self._sound_offset() | self._target_device_scenes() | self._screen_entities())
        if wanted == self._watched_model:
            return
        if self._unsub_models:
            self._unsub_models()
        self._watched_model = wanted
        self._unsub_models = async_track_state_change_event(self.hass, sorted(wanted), self._on_model_state)

    def _target_device_scenes(self) -> set[str]:
        """Every scene on a light target's device, with a state or not: at a Hue start or reload the
        scenes' states can arrive after the light's, and a target's smart scene (its on_scene) and
        group scenes then appear only with that state (its arrival rebuilds the model)."""
        targets = {t["entity"] for t in (self.model.get("light") or {}).get("targets", ())}
        if not targets:
            return set()
        devices = self._snapshot().entity_devices
        wanted = {devices[t] for t in targets if t in devices}
        return {e for e, d in devices.items() if d in wanted and e.startswith("scene.")}

    def _sound_offset(self) -> set[str]:
        """The offset sensor of the room's board, even while the model leaves it out (no number):
        any change of it can switch the unit between dBFS and dB SPL, so it rebuilds the model
        (_on_model_state)."""
        room = (self.model.get("room") or {}).get("id")
        if "sound" not in self.model or not room:
            self._sound_unit_entities = set()
            return set()
        found = sound_sensors(self._snapshot(), room)
        self._sound_unit_entities = {found[1]} if found and found[1] else set()
        return self._sound_unit_entities

    def _track_sound(self) -> None:
        """Follow the model's level sensor: a new one starts a new window with its current reading
        and the recorder's last 15 minutes."""
        wanted = (self.model.get("sound") or {}).get("entity")
        if wanted == self._sound.entity:
            return
        if self._unsub_sound:
            self._unsub_sound()
            self._unsub_sound = None
        self._sound = SoundWindow(wanted)
        if not wanted:
            return
        self._unsub_sound = async_track_state_change_event(self.hass, [wanted], self._on_sound_state)
        state = self.hass.states.get(wanted)
        if (value := _reading(state)) is not None:
            self._sound.add(state.last_updated, value)
        self._task(self._async_seed_sound(self._sound), "sound history")

    async def _async_seed_sound(self, window: SoundWindow) -> None:
        """The recorder's readings of the window's span, read in an executor job (the recorder's
        own when there is one), merged into the window unless the sensor has changed meanwhile."""
        start = dt_util.utcnow() - timedelta(seconds=SOUND_WINDOW_S)
        try:
            from homeassistant.helpers.recorder import get_instance  # noqa: PLC0415

            run = get_instance(self.hass).async_add_executor_job
        except Exception:  # noqa: BLE001 - no recorder: Home Assistant's executor
            run = self.hass.async_add_executor_job
        self._seeding = True
        try:
            samples = await run(recorder_history, self.hass, window.entity, start)
        finally:
            self._seeding = False
        if window is self._sound and samples:
            window.seed(samples)
            window.seeded = True
            if self._current_focus()[1] == SOUND_VIEW:
                self._sound_debouncer.async_schedule_call()

    @callback
    def _on_sound_state(self, event: Event) -> None:
        """A level reading: into the window; pushed only while the knob shows the sound view."""
        new = event.data.get("new_state")
        if (value := _reading(new)) is not None:
            self._sound.add(new.last_updated, value)
        if (not self._screen_off
                and self._current_focus() == ((self.model.get("room") or {}).get("id"), SOUND_VIEW)):
            self._sound_debouncer.async_schedule_call()

    def _home_entities(self) -> set[str]:
        """What the summaries and Climate & air screens show beyond the room's own model entities:
        Home's rooms' players and lights, and the Climate & air sensors (the room's and Home's
        rooms') with the climate-air limits they are judged by."""
        room = self.model.get("room")
        others = [e["id"] for e in self.model.get("home", ()) if e["id"] != HOME_ID]
        if not room and not others:
            return set()
        snapshot = self._snapshot()
        out: set[str] = set()
        climate = [room["id"]] if room and room["climate"] else []
        for area in others:
            parts = area_parts(snapshot, area)
            out.update(e for e in (parts["player"], parts["light"]) if e)
            if parts["climate"]:
                climate.append(area)
        for area in climate:
            sensors = climate_sensors(snapshot, area)
            out.update(sensors.values())
            comfort = comfort_room(snapshot, area)
            out.update(COMFORT_LIMIT.format(room=comfort, bound=b)
                       for b in ("temp_low", "temp_high", "humidity_low", "humidity_high"))
            out.update(AIR_LIMIT.format(reading=key, bound=b) for key in sensors
                       for b in ("fair", "poor") if key not in ("temp", "humidity"))
        return out

    def _own_entities(self) -> set[str]:
        """The knob's ESPHome entities (not this integration's settings entities)."""
        return {e.entity_id for e in er.async_entries_for_device(er.async_get(self.hass), self.device_id)
                if e.platform == ESPHOME}

    def _track_own(self) -> None:
        wanted = self._own_entities()
        if wanted == self._watched_own:
            return
        if self._unsub_own:
            self._unsub_own()
        self._watched_own = wanted
        self._unsub_own = (async_track_state_change_event(self.hass, sorted(wanted), self._on_own_state)
                           if wanted else None)

    def _device_available(self) -> bool:
        if not self._watched_own:
            # A knob without entities of its own: its registered actions are all there is to go by.
            action = self._action(ACTION_SET_MODEL)
            return bool(action) and self.hass.services.has_service(ESPHOME, action)
        for entity_id in self._watched_own:
            state = self.hass.states.get(entity_id)
            if state is not None and state.state != STATE_UNAVAILABLE:
                return True
        return False

    @callback
    def _update_connected(self) -> None:
        available = self._device_available()
        if available == self.connected:
            return
        self.connected = available
        if available:
            _LOGGER.debug("Knob %s connected", self.node)
            self._push_failure_logged = False
            self._task(self.async_connect(), "connect")
        else:
            # Normal for a knob that switched its Wi-Fi off (wifi_off_after_min) or is out of range:
            # one info line, no warning; nothing is pushed until it is back.
            _LOGGER.info("Knob %s disconnected (Wi-Fi off or out of reach); it gets everything again on wake",
                         self.node)
            self._waiting_for_actions = False

    # -- event handlers --

    @callback
    def _on_own_state(self, event: Event) -> None:
        self._update_connected()

    @callback
    def _on_model_state(self, event: Event) -> None:
        if event.data.get("entity_id") == ROOMS_ENTITY:
            self._model_debouncer.async_schedule_call()
            return
        if (event.data.get("entity_id") in self._sound_unit_entities
                or changes_model(event.data.get("old_state"), event.data.get("new_state"))):
            self._model_dirty = True
        self._values_debouncer.async_schedule_call()

    @callback
    def _on_registry(self, event: Event) -> None:
        # Any registry change can change the model; a device registry change of the knob's own
        # device can move it to another room (knob_area), and the model is rebuilt for that room.
        self._track_own()
        self._update_connected()
        self._model_debouncer.async_schedule_call()

    @callback
    def _on_service_registered(self, event: Event) -> None:
        if (self._waiting_for_actions and event.data.get("domain") == ESPHOME
                and event.data.get("service") == self._action(ACTION_SET_MODEL)):
            self._task(self.async_connect(), "connect")

    @callback
    def _on_input(self, event: Event) -> None:
        data = event.data
        if "device_id" in data:
            if data["device_id"] != self.device_id:
                return
        elif str(data.get("knob", "")).replace("-", "_") != self.node:
            return
        area, view, kind = data.get("area"), data.get("view"), data.get("kind")
        if kind == KIND_HELLO:
            self._on_hello(data.get("target"))
            return
        if kind == KIND_SCREEN:
            # Off: nobody sees Sound's level, so its once-a-second pushes wait (each one wakes the
            # knob's radio). Back on: the current values at once.
            off = data.get("target") == "off"
            if off != self._screen_off:
                self._screen_off = off
                if not off:
                    self._last_values = None
                    self._task(self._async_push_values(), "push values")
            return
        if kind == "focus":
            # Only a focus moves the focus: a turn or tap names the view its action belongs to
            # (Sound's volume turn says media, Now playing's tap says media), not the screen shown.
            if isinstance(area, str) and area:
                self._focus = (area, view if isinstance(view, str) else "")
            self._last_values = None  # a new focus: the knob waits for this view's values
            if (view == SOUND_VIEW and self._sound.entity and not self._sound.seeded
                    and not self._seeding):
                # Right after a Home Assistant start the recorder may not have been ready for the
                # first seed: try again now the view is shown.
                self._task(self._async_seed_sound(self._sound), "sound history")
            self._task(self._async_push_values(), "push values")
            return
        if kind == "turn":
            # The knob now shows its own value: the next values go out even when they equal the
            # last ones sent, so a player that refuses or clamps the change corrects the knob.
            self._last_values = None
        for domain, service, service_data in event_to_calls(data, self.model, self.settings,
                                                            states=_States(self.hass)):
            self._task(self._async_call(domain, service, service_data), f"{domain}.{service}")

    @callback
    def _on_hello(self, version: Any) -> None:
        """The knob (re)connected: everything again, connected or not before."""
        now = self.hass.loop.time()
        if self._last_hello is not None and now - self._last_hello < HELLO_DEBOUNCE_S:
            _LOGGER.debug("Knob %s: hello again within %s s, ignored", self.node, HELLO_DEBOUNCE_S)
            return
        self._last_hello = now
        self._screen_off = False  # a knob says so after its hello when its screen is off
        _LOGGER.debug("Knob %s: hello (protocol v%s), sending everything", self.node, version)
        self.connected = True
        self._push_failure_logged = False
        self._task(self.async_connect(), "connect")

    async def _async_call(self, domain: str, service: str, data: dict) -> None:
        try:
            await self.hass.services.async_call(domain, service, data, blocking=True)
        except Exception as err:  # noqa: BLE001 - HomeAssistantError, vol.Invalid, a bad integration
            _LOGGER.warning("Knob: %s.%s %s failed: %s", domain, service, data, err)

    # -- pushes --

    async def _async_send(self, suffix: str, variable: str, payload: Any) -> bool:
        action = self._action(suffix)
        if action is None:
            _LOGGER.warning("Knob device %s has no ESPHome node name; nothing sent", self.device_id)
            return False
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False,
                                                                  separators=(",", ":"))
        try:
            await self.hass.services.async_call(ESPHOME, action, {variable: text}, blocking=True)
        except Exception as err:  # noqa: BLE001 - HomeAssistantError, vol.Invalid, a bad integration
            # Once per connection: a knob that refuses every push would flood the log.
            if not self._push_failure_logged:
                self._push_failure_logged = True
                _LOGGER.warning("Knob: %s.%s failed (further failures until the next reconnect "
                                "are logged at debug): %s", ESPHOME, action, err)
            else:
                _LOGGER.debug("Knob: %s.%s failed: %s", ESPHOME, action, err)
            return False
        return True

    def _start_focus(self) -> tuple[str, str]:
        """The values the knob waits for after a wake into its start view (the knob opens the view
        itself). An app the room lacks now: the room's launcher (the knob opens the launcher);
        without a room: the overview."""
        view = self.settings.start_view
        room = (self.model.get("room") or {}).get("id")
        if view == START_LAST:
            return self._focus
        if view == "app:home" or room is None:
            return (HOME_ID, HOME_VIEW)
        app = view.removeprefix("app:")
        if app == "room" and self.model["room"]["climate"]:
            return (room, "climate")
        if app in ("media", "light") and app in self.model:
            return (room, app)
        if app == "shortcuts" and "shortcuts" in self.model:
            return (room, "shortcuts")
        if app == "screen" and self.model.get("screens"):
            return (room, SCREEN_VIEW)
        if app.startswith("screen:") and any(s["entity"] == app.removeprefix("screen:") for s in self.model.get("screens", ())):
            return (room, SCREEN_VIEW)
        return (room, LAUNCHER_VIEW)

    def _current_focus(self) -> tuple[str, str]:
        """The focus, if the model still has it, else the room's launcher (the overview without a
        room). The room's views need their part; Home's rooms show a summary or Climate & air."""
        area, view = self._focus
        model = self.model
        room = (model.get("room") or {}).get("id")
        if area == HOME_ID:
            return (area, view)
        if area == room:
            needs = {"media": "media" in model, "light": "light" in model, "climate": model["room"]["climate"],
                     "air": model["room"]["climate"],
                     SOUND_VIEW: "sound" in model, SCREEN_VIEW: "screens" in model}
            if needs.get(view, True):
                return (area, view)
            return (room, LAUNCHER_VIEW)
        if any(e["id"] == area for e in model.get("home", ())) and view in ("carousel", "climate"):
            return (area, view)
        return (room, LAUNCHER_VIEW) if room else (HOME_ID, HOME_VIEW)

    async def async_connect(self) -> None:
        """Everything the knob needs after a (re)connect: model, settings, values."""
        action = self._action(ACTION_SET_MODEL)
        if not action or not self.hass.services.has_service(ESPHOME, action):
            self._waiting_for_actions = True
            _LOGGER.debug("Knob %s: waiting for its actions to be registered", self.node)
            return
        self._waiting_for_actions = False
        async with self._send_lock:
            if not self.connected:
                return
            self._set_model(self._build_model())
            self._model_dirty = False
            self._focus = self._start_focus()
            self._last_values = None
            await self._async_send(ACTION_SET_MODEL, "model", self.model)
            await self._async_send(ACTION_SET_SETTINGS, "settings", settings_payload(self.settings))
            await self._async_send_values()

    async def _async_send_model(self) -> None:
        self._last_values = None  # the knob asks for its focus again after a model
        await self._async_send(ACTION_SET_MODEL, "model", self.model)

    async def _async_send_values(self) -> None:
        """The values of the current focus, unless the knob already has exactly these."""
        area, view = self._current_focus()
        samples = self._sound.values(dt_util.utcnow()) if view == SOUND_VIEW else ()
        values = build_values(self._snapshot(), self.model, area, view, sound_samples=samples)
        if values == self._last_values:
            return
        if await self._async_send(ACTION_SET_VALUES, "values", values):
            self._last_values = values

    async def _async_push_values(self) -> None:
        """The values of the current focus; the model first when a state change may have changed it
        (`_model_dirty`)."""
        if not self.connected or self._waiting_for_actions:
            return
        async with self._send_lock:
            if self._model_dirty:
                self._model_dirty = False
                if self._set_model(self._build_model()):
                    await self._async_send_model()
            await self._async_send_values()

    async def _async_refresh_model(self) -> None:
        """After a registry or store change: a new model goes to the knob, with its values."""
        changed = self._set_model(self._build_model())
        self._model_dirty = False
        self._track_model()  # the rooms' sensors can change while the model stays the same
        if not changed or not self.connected or self._waiting_for_actions:
            return
        async with self._send_lock:
            await self._async_send_model()
            await self._async_send_values()

    # -- settings --

    async def async_update_settings(self, **changes: Any) -> None:
        """Store changed number or select settings in the entry's options and send them to the knob."""
        options = {**self.entry.options, **changes}
        self.hass.config_entries.async_update_entry(self.entry, options=options)
        self.settings = settings_from_options(options, self.store_data)
        self._notify()
        if OPT_SCREENS_OFF in changes:
            # A screen switched on or off changes the model, not the knob's settings.
            await self._async_refresh_model()
            return
        if not self.connected or self._waiting_for_actions:
            return
        async with self._send_lock:
            await self._async_send(ACTION_SET_SETTINGS, "settings", settings_payload(self.settings))

    async def async_update_store(self, patch: Mapping[str, Any]) -> dict:
        """Apply a patch to the per-room settings (store.merge; ValueError when it is not valid) and
        send the knob what changed: the model when it changed, then the settings. Offline, the next
        connect sends both from the store."""
        self.store_data = await self.knob_store.async_update(patch)
        self.settings = settings_from_options(self.entry.options, self.store_data)
        self._track_radar()
        changed = self._set_model(self._build_model())
        self._model_dirty = False
        self._track_model()
        self._notify()
        if self.connected and not self._waiting_for_actions:
            async with self._send_lock:
                if changed:
                    await self._async_send_model()
                await self._async_send(ACTION_SET_SETTINGS, "settings", settings_payload(self.settings))
                if changed:
                    await self._async_send_values()
        return self.store_data

    def settings_choices(self) -> dict:
        """What the settings card offers: the knob's room ({id, name}, None without an area), the
        areas (with what each has), players, each area's scenes in the default order, the entities
        a quick action can start, presence sensors; for the Light app's zones and on-scenes: every
        light (`lights`), the scenes each can offer (`scenes_by_light`: the knob room's light its
        room's scenes, any other light its Hue group's; lights without any left out) and the smart
        scene a tap "on" activates by default (`on_scene_defaults`, lights without one left out)."""
        snapshot = self._snapshot()
        lang = self._lang()
        room = self.knob_area()
        areas, scenes = [], {}
        for area_id in ordered_area_ids(snapshot):
            areas.append({"id": area_id, "name": area_name(snapshot, area_id, lang), "has": {
                "media": area_player(snapshot, area_id) is not None,
                "light": chosen_light(snapshot, area_id) is not None,
                # The same function as the model's room.climate.
                "climate": bool(climate_sensors(snapshot, area_id))}})
            listed = area_scenes(snapshot, area_id)
            if listed:
                scenes[area_id] = [{"id": sid, "label": snapshot.states[sid].attributes.get("friendly_name") or sid}
                                   for sid in listed]
        ids = sorted(self.hass.states.async_entity_ids())
        lights = [e for e in ids if e.startswith("light.")]
        scenes_by_light, on_scene_defaults = {}, {}
        for light in lights:
            listed = target_scenes(snapshot, room, light) if room else group_scenes(snapshot, light)
            if listed:
                scenes_by_light[light] = [
                    {"id": sid, "label": snapshot.states[sid].attributes.get("friendly_name") or sid} for sid in listed]
            if found := smart_scene(snapshot, light):
                on_scene_defaults[light] = found
        return {
            # `light`: the room's own light, the model's first light target (chosen_light, the home
            # inputs' lights included), None when it has none or its views hide Light.
            "knob_area": {"id": room, "name": area_name(snapshot, room, lang),
                          "light": area_parts(snapshot, room)["light"]} if room else None,
            "areas": areas,
            "players": [e for e in ids if e.startswith("media_player.")],
            "scenes": scenes,
            "actions_available": [e for e in ids if e.split(".", 1)[0] in ACTION_DOMAINS],
            "lights": lights,
            "scenes_by_light": scenes_by_light,
            "on_scene_defaults": on_scene_defaults,
            "radar_candidates": [e for e in ids if e.startswith("binary_sensor.") and (
                self.hass.states.get(e).attributes.get("device_class") in RADAR_CLASSES)],
        }

    # -- the radar link --

    def _track_radar(self) -> None:
        radar = self.store_data["radar"]
        wanted = radar["entity_id"] if radar["enabled"] else None
        if wanted == self._watched_radar:
            return
        if self._unsub_radar:
            self._unsub_radar()
        self._cancel_radar_off()
        self._radar_off_since = None
        self._watched_radar = wanted
        self._unsub_radar = async_track_state_change_event(self.hass, [wanted], self._on_radar) if wanted else None

    @callback
    def _on_radar(self, event: Event) -> None:
        """Presence after an absence (a real off for RADAR_AWAY_S or more, or none seen): the
        screen on. A real on -> off: the screen off once the sensor has stayed off RADAR_AWAY_S.
        A short off between two ons (a sensor that flaps while someone sits still) says nothing.
        An unavailable or unknown sensor says nothing, and neither does one that comes back from
        there as off, so the screen is never switched off for want of a reading."""
        new, old = event.data.get("new_state"), event.data.get("old_state")
        was = old.state if old is not None else None
        if new is None or new.state == was:
            return  # gone, or an attribute change
        if new.state == STATE_ON:
            self._cancel_radar_off()
            since, self._radar_off_since = self._radar_off_since, None
            if since is None or (new.last_changed - since).total_seconds() >= RADAR_AWAY_S:
                self._send_radar_screen(STATE_ON)
        elif new.state == STATE_OFF and was == STATE_ON:
            self._cancel_radar_off()
            self._radar_off_since = new.last_changed

            @callback
            def _off(_now: datetime) -> None:
                self._radar_off_timer = None
                self._send_radar_screen(STATE_OFF)

            self._radar_off_timer = async_call_later(self.hass, RADAR_AWAY_S, _off)
        elif new.state != STATE_OFF:
            # Unavailable or unknown: no off for want of a reading, and the absence is unknown.
            self._cancel_radar_off()
            self._radar_off_since = None

    def _send_radar_screen(self, mode: str) -> None:
        if self.connected and not self._waiting_for_actions:
            self._task(self._async_send(ACTION_SET_SCREEN, "mode", mode), "set screen")

    def _cancel_radar_off(self) -> None:
        if self._radar_off_timer is not None:
            self._radar_off_timer()
            self._radar_off_timer = None


# The device classes of a presence sensor the radar link can follow.
RADAR_CLASSES = ("occupancy", "presence", "motion")
