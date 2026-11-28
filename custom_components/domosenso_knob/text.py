"""Text setting: the quick actions, a JSON list of {entity_id, label, icon?, confirm?, area?}.

The prototype edits them on the device page; a card comes later.
"""
from __future__ import annotations

import json

from homeassistant.components.text import TextEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN, OPT_ACTIONS
from .coordinator import actions_from_list, actions_to_list
from .entity import KnobSettingEntity

# Home Assistant keeps at most 255 characters in a state.
MAX_TEXT = 255


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([KnobQuickActions(entry.runtime_data)])


class KnobQuickActions(KnobSettingEntity, TextEntity):
    _attr_native_max = MAX_TEXT

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "quick_actions")

    @property
    def native_value(self) -> str:
        return json.dumps(actions_to_list(self.coordinator.settings.actions), ensure_ascii=False,
                          separators=(",", ":"))

    async def async_set_value(self, value: str) -> None:
        try:
            actions = actions_from_list(json.loads(value or "[]"))
        except ValueError as err:  # json.JSONDecodeError is a ValueError
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="invalid_actions",
                translation_placeholders={"error": str(err)}) from err
        await self.coordinator.async_update_settings(**{OPT_ACTIONS: actions_to_list(actions)})
