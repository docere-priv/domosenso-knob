"""Select settings: the start view after a wake (last used, the launcher, or one of the room's apps),
and the screen the Screen app drives (auto: the one in the knob's area, else the first; none; or a
screen's sensor)."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import OPT_SCREEN, OPT_START_VIEW
from .entity import KnobSettingEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([KnobStartView(entry.runtime_data), KnobScreenSelect(entry.runtime_data)])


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


class KnobScreenSelect(KnobSettingEntity, SelectEntity):
    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "screen")

    @property
    def options(self) -> list[str]:
        options = self.coordinator.screen_options()
        current = self.coordinator.settings.screen
        # A chosen screen Home Assistant no longer finds stays listed, so the state stays valid.
        return options if current in options else [*options, current]

    @property
    def current_option(self) -> str:
        return self.coordinator.settings.screen

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_update_settings(**{OPT_SCREEN: option})
