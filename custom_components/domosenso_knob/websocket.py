"""The settings card's websocket API, admins only (as Pocket's home settings):

- `domosenso_knob/settings` {entry_id} -> {settings, areas, players, scenes, actions_available,
  radar_candidates}: the stored settings and what the card can offer;
- `domosenso_knob/settings/update` {entry_id, patch} -> {settings}: a deep merge into the store
  (store.merge); the knob gets the new model and settings at once, or on its next connect.
"""
from __future__ import annotations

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
        connection.send_result(msg["id"], {"settings": coordinator.store_data, **coordinator.settings_choices()})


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
