"""Domosenso Knob: drives a handheld round ESPHome knob from Home Assistant."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from .coordinator import KnobCoordinator

PLATFORMS = ["number", "select"]

_LOGGER = logging.getLogger(__name__)

# The prototype's quick-actions text entity: its value moves into the store (store.py), once.
OLD_TEXT_KEY = "quick_actions"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    # Imported here so the pure core (const, model, values, dispatch) loads without Home Assistant.
    from homeassistant.exceptions import ConfigEntryNotReady  # noqa: PLC0415

    from .const import DOMAIN  # noqa: PLC0415
    from .coordinator import KnobCoordinator  # noqa: PLC0415
    from .websocket import async_register  # noqa: PLC0415

    coordinator = KnobCoordinator(hass, entry)
    if coordinator.device is None:
        raise ConfigEntryNotReady(f"The knob's device {coordinator.device_id} is not in the device registry")
    await _async_migrate_text_actions(hass, entry, coordinator)
    await coordinator.async_start()
    entry.runtime_data = coordinator
    domain_data = hass.data.setdefault(DOMAIN, {})
    if not domain_data.get("websocket"):
        domain_data["websocket"] = True
        async_register(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    from .store import KnobStore  # noqa: PLC0415

    await KnobStore(hass, entry.entry_id).async_remove()


async def _async_migrate_text_actions(hass: HomeAssistant, entry: ConfigEntry,
                                      coordinator: KnobCoordinator) -> None:
    """The prototype kept the quick actions in the entry's options, edited by a text entity: they
    move into the store (the apartment's list, or an area's when the action names one), the option
    goes, and the text entity leaves the entity registry."""
    from homeassistant.helpers import entity_registry as er  # noqa: PLC0415

    from .const import DOMAIN, OPT_ACTIONS  # noqa: PLC0415
    from .coordinator import actions_from_list  # noqa: PLC0415
    from .store import area_settings  # noqa: PLC0415

    if OPT_ACTIONS in entry.options:
        try:
            actions = actions_from_list(entry.options[OPT_ACTIONS])
        except ValueError as err:
            _LOGGER.warning("Knob: the old quick actions are not valid and are dropped: %s", err)
            actions = ()
        data = await coordinator.knob_store.async_load()
        home = list(data["home_actions"])
        areas: dict[str, list[dict]] = {}
        for action in actions:
            item = {"entity_id": action.entity_id, "label": action.label, "icon": action.icon,
                    "confirm": action.confirm}
            target = home if action.area is None else areas.setdefault(
                action.area, list(area_settings(data, action.area)["actions"]))
            # An interrupted earlier migration may have saved some already.
            if all(a["entity_id"] != item["entity_id"] for a in target):
                target.append(item)
        try:
            await coordinator.knob_store.async_update(
                {"home_actions": home, "areas": {a: {"actions": items} for a, items in areas.items()}})
        except ValueError as err:  # an action of a domain a quick action cannot start
            _LOGGER.warning("Knob: the old quick actions could not be moved and are dropped: %s", err)
        else:
            _LOGGER.info("Knob: %d quick actions moved from the text entity into the knob's settings",
                         len(actions))
        hass.config_entries.async_update_entry(
            entry, options={k: v for k, v in entry.options.items() if k != OPT_ACTIONS})
    registry = er.async_get(hass)
    old = registry.async_get_entity_id("text", DOMAIN, f"{coordinator.device_id}_{OLD_TEXT_KEY}")
    if old:
        registry.async_remove(old)
