"""The settings entities' base: on the knob's own device, in the config category."""
from __future__ import annotations

from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .coordinator import KnobCoordinator


class KnobSettingEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: KnobCoordinator, key: str) -> None:
        self.coordinator = coordinator
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.device_id}_{key}"
        device = coordinator.device
        # The ESPHome device, found by its connections (its MAC): no second device for the knob.
        self._attr_device_info = DeviceInfo(connections=set(device.connections) if device else set(),
                                            identifiers=set(device.identifiers) if device else set())

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.coordinator.async_add_listener(self.async_write_ha_state))
