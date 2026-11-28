"""Config flow: pick one of the ESPHome devices whose project is `domosenso.knob`."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.selector import (
    SelectOptionDict, SelectSelector, SelectSelectorConfig, SelectSelectorMode)

from .const import CONF_DEVICE_ID, DOMAIN, PROJECT_MANUFACTURER, PROJECT_MODEL


def knob_devices(hass: HomeAssistant) -> list[dr.DeviceEntry]:
    """ESPHome devices with `project: name: domosenso.knob` (HA's ESPHome integration stores it
    as manufacturer "domosenso" and model "knob")."""
    registry = dr.async_get(hass)
    found: dict[str, dr.DeviceEntry] = {}
    for entry in hass.config_entries.async_entries("esphome"):
        for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
            if device.manufacturer == PROJECT_MANUFACTURER and device.model == PROJECT_MODEL:
                found.setdefault(device.id, device)
    return list(found.values())


class KnobConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        configured = {e.unique_id for e in self._async_current_entries()}
        devices = [d for d in knob_devices(self.hass) if d.id not in configured]
        if user_input is not None:
            device = next((d for d in devices if d.id == user_input[CONF_DEVICE_ID]), None)
            if device is None:
                return self.async_abort(reason="already_configured")
            await self.async_set_unique_id(device.id)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title=device.name_by_user or device.name or device.id,
                                           data={CONF_DEVICE_ID: device.id})
        if not devices:
            return self.async_abort(reason="no_devices")
        options = [SelectOptionDict(value=d.id, label=d.name_by_user or d.name or d.id) for d in devices]
        schema = vol.Schema({vol.Required(CONF_DEVICE_ID): SelectSelector(
            SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST))})
        return self.async_show_form(step_id="user", data_schema=schema)
