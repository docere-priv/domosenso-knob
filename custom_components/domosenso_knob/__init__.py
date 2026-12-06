"""Domosenso Knob: drives a handheld round ESPHome knob from Home Assistant."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from .coordinator import KnobCoordinator

PLATFORMS = ["number", "select", "switch"]

_LOGGER = logging.getLogger(__name__)

# The prototype's quick-actions text entity: its value moves into the store (store.py), once.
OLD_TEXT_KEY = "quick_actions"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    # Imported here so the pure core (const, model, values, dispatch) loads without Home Assistant.
    from homeassistant.exceptions import ConfigEntryNotReady  # noqa: PLC0415

    from .const import DOMAIN  # noqa: PLC0415
    from .coordinator import KnobCoordinator  # noqa: PLC0415
    from .websocket import async_register, load_icons  # noqa: PLC0415

    _migrate_screen_option(hass, entry)
    coordinator = KnobCoordinator(hass, entry)
    if coordinator.device is None:
        raise ConfigEntryNotReady(f"The knob's device {coordinator.device_id} is not in the device registry")
    await _async_migrate_text_actions(hass, entry, coordinator)
    await coordinator.async_start()
    entry.runtime_data = coordinator
    domain_data = hass.data.setdefault(DOMAIN, {})
    if "icons" not in domain_data:
        domain_data["icons"] = await hass.async_add_executor_job(load_icons)
    if not domain_data.get("websocket"):
        domain_data["websocket"] = True
        async_register(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


def _migrate_screen_option(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """SPEC-059 amendment 26: the `screen` select's choice becomes the screens switched off, once,
    and the select leaves the entity registry (a switch per screen replaces it)."""
    from homeassistant.helpers import entity_registry as er  # noqa: PLC0415

    from .const import CONF_DEVICE_ID, DOMAIN  # noqa: PLC0415
    from .coordinator import migrate_screen_option  # noqa: PLC0415

    registry = er.async_get(hass)
    ids = set(hass.states.async_entity_ids("sensor")) | set(registry.entities)
    options = migrate_screen_option(entry.options, {e for e in ids if e.startswith("sensor.") and e.endswith("_screen")})
    if options is not None:
        _LOGGER.info("Knob: the Screen select's choice %r is now the screens switched off: %s",
                     entry.options.get("screen"), options["screens_off"])
        hass.config_entries.async_update_entry(entry, options=options)
    select = registry.async_get_entity_id("select", DOMAIN, f"{entry.data[CONF_DEVICE_ID]}_screen")
    if select:
        registry.async_remove(select)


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
    from .store import area_settings, check_action  # noqa: PLC0415

    if OPT_ACTIONS in entry.options:
        raw = entry.options[OPT_ACTIONS]
        if not isinstance(raw, list):
            _LOGGER.warning("Knob: the old quick actions are not a list and are dropped: %r", raw)
            raw = []
        data = await coordinator.knob_store.async_load()
        home = list(data["home_actions"])
        areas: dict[str, list[dict]] = {}
        moved = 0
        # Each action on its own: a bad one is dropped, the others move.
        for item in raw:
            try:
                action = check_action(item)
            except ValueError as err:
                _LOGGER.warning("Knob: an old quick action is not valid and is dropped: %s", err)
                continue
            area = item.get("area") if isinstance(item.get("area"), str) and item.get("area") else None
            target = home if area is None else areas.setdefault(area, list(area_settings(data, area)["actions"]))
            # An interrupted earlier migration may have saved some already.
            if all(a["entity_id"] != action["entity_id"] for a in target):
                target.append(action)
                moved += 1
        try:
            await coordinator.knob_store.async_update(
                {"home_actions": home, "areas": {a: {"actions": items} for a, items in areas.items()}})
        except Exception as err:  # noqa: BLE001 - a store that cannot save must not stop the knob
            # The option stays, so the next start tries again.
            _LOGGER.warning("Knob: the old quick actions could not be moved into the knob's settings: %s", err)
        else:
            _LOGGER.info("Knob: %d quick actions moved from the text entity into the knob's settings", moved)
            hass.config_entries.async_update_entry(
                entry, options={k: v for k, v in entry.options.items() if k != OPT_ACTIONS})
    registry = er.async_get(hass)
    old = registry.async_get_entity_id("text", DOMAIN, f"{coordinator.device_id}_{OLD_TEXT_KEY}")
    if old:
        registry.async_remove(old)
