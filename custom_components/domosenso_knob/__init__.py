"""Domosenso Knob: drives a handheld round ESPHome knob from Home Assistant."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

PLATFORMS = ["number", "select", "text"]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    # Imported here so the pure core (const, model, values, dispatch) loads without Home Assistant.
    from homeassistant.exceptions import ConfigEntryNotReady  # noqa: PLC0415

    from .coordinator import KnobCoordinator  # noqa: PLC0415

    coordinator = KnobCoordinator(hass, entry)
    if coordinator.device is None:
        raise ConfigEntryNotReady(f"The knob's device {coordinator.device_id} is not in the device registry")
    await coordinator.async_start()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded
