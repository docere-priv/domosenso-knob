"""The settings card's websocket API, admins only (as Pocket's home settings):

- `domosenso_knob/settings` {entry_id} -> {settings, knob_area, areas, players, scenes,
  actions_available, lights, scenes_by_light, on_scene_defaults, radar_candidates, icons}: the stored
  settings and what the card can offer (`lights`: the light entities a room's `zones` may name;
  `scenes_by_light`: {light: [{id, label}]} the scenes an `on_scenes` entry may pick for it;
  `on_scene_defaults`: {light: scene} its Hue smart scene, used when no `on_scenes` entry is set);
  `knob_area` is the knob's room ({id, name, light: its own light or None}, None when its device has no area), `icons` the MDI
  names the firmware draws (knob_icons.json, read once in an executor job at setup, see load_icons; a copy of the catalog's components/knob/icons.yaml;
  any other icon draws as the generic mdi:gesture-tap);
- `domosenso_knob/settings/update` {entry_id, patch} -> {settings}: a deep merge into the store
  (store.merge); the knob gets the new model and settings at once, or on its next connect.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN


@callback
def async_register(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_settings)
    websocket_api.async_register_command(hass, ws_update)


def _coordinator(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]):
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "No loaded knob with this entry id")
        return None
    return entry.runtime_data


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/settings", vol.Required("entry_id"): str})
@callback
def ws_settings(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    coordinator = _coordinator(hass, connection, msg)
    if coordinator is not None:
        connection.send_result(msg["id"], {"settings": coordinator.store_data, **coordinator.settings_choices(),
                                              "icons": hass.data[DOMAIN]["icons"]})


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/settings/update",
                                  vol.Required("entry_id"): str, vol.Required("patch"): dict})
@websocket_api.async_response
async def ws_update(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    coordinator = _coordinator(hass, connection, msg)
    if coordinator is None:
        return
    try:
        settings = await coordinator.async_update_store(msg["patch"])
    except ValueError as err:
        connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, str(err))
        return
    connection.send_result(msg["id"], {"settings": settings})


def load_icons() -> list[str]:
    """The MDI names the firmware draws, in the catalog's order. Blocking file read: call it in an
    executor job (hass.async_add_executor_job), never on the event loop."""
    path = Path(__file__).parent / "knob_icons.json"
    return list(json.loads(path.read_text(encoding="utf-8"))["icons"])
