"""Select settings: the start view after a wake (last used, the launcher, or one of the room's apps,
each Screen app by its screen's sensor). Amendment 26 replaced the Screen select with a switch per
screen (switch.py)."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import OPT_START_VIEW
from .entity import KnobSettingEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([KnobStartView(entry.runtime_data)])


class KnobStartView(KnobSettingEntity, SelectEntity):
    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "start_view")

    @property
    def options(self) -> list[str]:
        options = self.coordinator.start_view_options()
        current = self.coordinator.settings.start_view
        # A chosen app the room no longer has stays listed, so the state stays valid.
        return options if current in options else [*options, current]

    @property
    def current_option(self) -> str:
        return self.coordinator.settings.start_view

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_update_settings(**{OPT_START_VIEW: option})
