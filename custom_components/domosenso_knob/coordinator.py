"""KnobCoordinator: one config entry, one ESPHome knob.

It fills a Snapshot from Home Assistant's registries and states, keeps the model, and pushes
`set_model`, `set_settings` and `set_values` to the knob; it turns the knob's events into service
calls (dispatch.py).

Connection: the knob counts as connected while any of its own ESPHome entities is available (HA's
ESPHome integration marks all of them unavailable when the API connection drops). Each change
from not connected to connected sends set_model, set_settings, then set_values for the start view.
When the actions are not registered yet (right after a Home Assistant start) it waits for
`set_model` to be registered.
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_SERVICE_REGISTERED, STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import CoreState, Event, HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.event import async_track_state_change_event

from .const import (
    ACTION_SET_MODEL, ACTION_SET_SCREEN, ACTION_SET_SETTINGS, ACTION_SET_VALUES, CONF_DEVICE_ID, CONF_ROOMS,
    AIR_LIMIT, COMFORT_LIMIT, DEBOUNCE_S, DOMAIN, EVENT_INPUT, HOME_ID, HOME_VIEW, MEDIA_ID, OPT_ACTIVE_LEVEL,
    OPT_BRIGHTNESS_STEP, OPT_DIM_AFTER, OPT_DIM_LEVEL, OPT_OFF_AFTER, OPT_START_VIEW, OPT_VOLUME_STEP,
    OPT_WIFI_OFF_AFTER, POCKET_STORE_KEY, PROTOCOL_VERSION, ROOMS_ATTRIBUTE, ROOMS_ENTITY, START_LAST, START_MODES)
from .dispatch import event_to_calls
from .model import (
    GONE, Area, EntityState, KnobSettings, QuickAction, Snapshot, area_name, area_player, area_scenes,
    build_model, chosen_light, climate_sensors, comfort_room, ordered_area_ids, resolve_media_area)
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
        start_view=str(options.get(OPT_START_VIEW, defaults.start_view)),
        volume_step=int(options.get(OPT_VOLUME_STEP, defaults.volume_step)),
        brightness_step=int(options.get(OPT_BRIGHTNESS_STEP, defaults.brightness_step)),
        actions=actions)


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


def snapshot_from_hass(hass: HomeAssistant, rooms: tuple, store: Mapping[str, Any] | None,
                       settings: Mapping[str, Any] | None = None) -> Snapshot:
    """The Snapshot the core needs: shown entities by area, as Pocket's home-model.js places them
    (`shown` and `areaOfEntity`): not hidden, not disabled, no entity category; the entity's own
    area, else its device's, unless the device is disabled."""
    devices = dr.async_get(hass)
    by_area: dict[str, list[str]] = {}
    for entry in er.async_get(hass).entities.values():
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
                    states=_States(hass), rooms=tuple(rooms), store=store, settings=settings)


def model_entities(model: Mapping[str, Any]) -> set[str]:
    """The entities whose state the knob shows or offers."""
    out = {e["entity"] for e in model.get("media", {}).values()}
    for entry in model.get("light", {}).values():
        out.add(entry["entity"])
        out.update(s["id"] for s in entry.get("scenes", ()))
    out.update(a["id"] for actions in model.get("actions", {}).values() for a in actions)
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


# The attributes the model reads (sources, scene and area labels, light groups); a change of any
# other attribute changes only the values.
MODEL_ATTRIBUTES = ("source_list", "supported_features", "friendly_name", "entity_id", "is_hue_group",
                    "hue_type")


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
    options = [START_LAST, HOME_ID, *START_MODES]
    for entry in model.get("carousel", ()):
        options.extend(f"{entry['id']}/{view}" for view in entry.get("views", ()))
    return options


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
        # The last area the knob used for media, and the area the Media mode's values last showed
        # (what a turn or tap on `_media` goes to). In memory only: a restart forgets them.
        self._media_last: str | None = None
        self._media_shown: str | None = None
        self._waiting_for_actions = False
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
        self._watched_model: set[str] = set()
        self._watched_own: set[str] = set()
        self._send_lock = asyncio.Lock()
        self._values_debouncer = Debouncer(hass, _LOGGER, cooldown=DEBOUNCE_S, immediate=False,
                                           function=self._async_push_values)
        self._model_debouncer = Debouncer(hass, _LOGGER, cooldown=DEBOUNCE_S, immediate=False,
                                          function=self._async_refresh_model)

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
        for unsub in (self._unsub_models, self._unsub_own, self._unsub_radar):
            if unsub:
                unsub()
        self._unsub_models = self._unsub_own = self._unsub_radar = None
        self._values_debouncer.async_shutdown()
        self._model_debouncer.async_shutdown()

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
        return build_model(self._snapshot(), self.settings, self._lang(), logged_cuts=self._logged_cuts)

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
        radar = self.store_data["radar"]["entity_id"]
        wanted = (model_entities(self.model) | {ROOMS_ENTITY} | room_sensors(self._rooms())
                  | (store_entities(self.store_data) - {radar}) | self._climate_entities())
        if wanted == self._watched_model:
            return
        if self._unsub_models:
            self._unsub_models()
        self._watched_model = wanted
        self._unsub_models = async_track_state_change_event(self.hass, sorted(wanted), self._on_model_state)

    def _climate_entities(self) -> set[str]:
        """The Climate & air screens' sensors and the climate-air limits they are judged by."""
        rooms = self.model.get("climate_rooms", ())
        if not rooms:
            return set()
        snapshot = self._snapshot()
        out: set[str] = set()
        for room in rooms:
            out.update(climate_sensors(snapshot, room["id"]).values())
            comfort = comfort_room(snapshot, room["id"])
            out.update(COMFORT_LIMIT.format(room=comfort, bound=b)
                       for b in ("temp_low", "temp_high", "humidity_low", "humidity_high"))
            out.update(AIR_LIMIT.format(reading=key, bound=b) for key in climate_sensors(snapshot, room["id"])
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
        if changes_model(event.data.get("old_state"), event.data.get("new_state")):
            self._model_dirty = True
        self._values_debouncer.async_schedule_call()

    @callback
    def _on_registry(self, event: Event) -> None:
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
        if isinstance(area, str) and area:
            self._focus = (area, view if isinstance(view, str) else "")
            if view == "media" and area in self.model.get("media", {}):
                self._media_last = area  # the Media mode falls back to it
        if kind == "focus":
            self._last_values = None  # a new focus: the knob waits for this view's values
            self._task(self._async_push_values(), "push values")
            return
        if kind == "turn":
            # The knob now shows its own value: the next values go out even when they equal the
            # last ones sent, so a player that refuses or clamps the change corrects the knob.
            self._last_values = None
        if area == MEDIA_ID and self._media_shown in self.model.get("media", {}):
            # The Media mode acts on the player the knob shows, not on one that started since the
            # last values push; only before any push does dispatch resolve `_media` itself.
            data = {**data, "area": self._media_shown}
        for domain, service, service_data in event_to_calls(data, self.model, self.settings,
                                                            states=_States(self.hass), media_last=self._media_last):
            self._task(self._async_call(domain, service, service_data), f"{domain}.{service}")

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
        view = self.settings.start_view
        if view in (HOME_ID, "mode:rooms"):
            return (HOME_ID, HOME_VIEW)
        # A mode's first screen (the knob opens the mode itself; this is the values it waits for).
        if view == "mode:media" and self.model.get("media"):
            return (MEDIA_ID, "media")
        if view == "mode:climate" and self.model.get("climate_rooms"):
            return (self.model["climate_rooms"][0]["id"], "climate")
        if view == "mode:lights" and self.model.get("light_rooms"):
            return (self.model["light_rooms"][0], "light")
        if view in START_MODES:
            return (HOME_ID, HOME_VIEW)
        if view != START_LAST and "/" in view:
            area, _, sub = view.partition("/")
            return (area, sub)
        return self._focus

    def _current_focus(self) -> tuple[str, str]:
        area, view = self._focus
        model = self.model
        # An area the model no longer has falls back to the overview. The modes reach areas outside
        # the carousel: the Media mode's, the Climate & air lens and the Lights mode.
        known = (area == HOME_ID or any(e["id"] == area for e in model.get("carousel", ()))
                 or (area == MEDIA_ID and model.get("media"))
                 or (view == "media" and area in model.get("media", {}))
                 or (view == "light" and area in model.get("light", {}))
                 or (view == "climate" and any(r["id"] == area for r in model.get("climate_rooms", ()))))
        return (area, view) if known else (HOME_ID, HOME_VIEW)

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
        snapshot = self._snapshot()
        resolved = None
        if area == MEDIA_ID:
            # What the Media mode shows is now the last area used for media.
            resolved = resolve_media_area(self.model, snapshot.states, self._media_last)
            self._media_last = resolved or self._media_last
        values = build_values(snapshot, self.model, area, view, media_last=self._media_last)
        if values == self._last_values:
            return
        if await self._async_send(ACTION_SET_VALUES, "values", values):
            self._last_values = values
            if area == MEDIA_ID:
                self._media_shown = resolved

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
        """What the settings card offers: the areas (with what each has), players, each area's
        scenes in the default order, the entities a quick action can start, presence sensors."""
        snapshot = self._snapshot()
        lang = self._lang()
        areas, scenes = [], {}
        for area_id in ordered_area_ids(snapshot):
            areas.append({"id": area_id, "name": area_name(snapshot, area_id, lang), "has": {
                "media": area_player(snapshot, area_id) is not None,
                "light": chosen_light(snapshot, area_id) is not None,
                # The same function as the model's climate_rooms.
                "climate": bool(climate_sensors(snapshot, area_id))}})
            listed = area_scenes(snapshot, area_id)
            if listed:
                scenes[area_id] = [{"id": sid, "label": snapshot.states[sid].attributes.get("friendly_name") or sid}
                                   for sid in listed]
        ids = sorted(self.hass.states.async_entity_ids())
        return {
            "areas": areas,
            "players": [e for e in ids if e.startswith("media_player.")],
            "scenes": scenes,
            "actions_available": [e for e in ids if e.split(".", 1)[0] in ACTION_DOMAINS],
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
        self._watched_radar = wanted
        self._unsub_radar = async_track_state_change_event(self.hass, [wanted], self._on_radar) if wanted else None

    @callback
    def _on_radar(self, event: Event) -> None:
        """Presence on: the screen on. A real on -> off: the screen off. An unavailable or unknown
        sensor says nothing, and neither does one that comes back from there as off, so the screen
        is never switched off for want of a reading."""
        new, old = event.data.get("new_state"), event.data.get("old_state")
        was = old.state if old is not None else None
        if new is None or new.state == was:
            return  # gone, or an attribute change
        if not (new.state == STATE_ON or (new.state == STATE_OFF and was == STATE_ON)):
            return
        if self.connected and not self._waiting_for_actions:
            self._task(self._async_send(ACTION_SET_SCREEN, "mode", new.state), "set screen")


# The device classes of a presence sensor the radar link can follow.
RADAR_CLASSES = ("occupancy", "presence", "motion")
