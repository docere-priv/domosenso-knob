"""Number settings: dim after (s), off after (s, 0: never; at or below dim after the knob goes
straight to off), Wi-Fi off after (min, 0: never), dim level (%), active brightness (%) and the volume
and brightness steps per detent (%). The steps' ranges are the firmware's clamps (knob_ui.cpp
set_settings)."""
from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    OPT_ACTIVE_LEVEL, OPT_BRIGHTNESS_STEP, OPT_DIM_AFTER, OPT_DIM_LEVEL, OPT_OFF_AFTER, OPT_VOLUME_STEP,
    OPT_WIFI_OFF_AFTER)
from .entity import KnobSettingEntity


@dataclass(frozen=True)
class _Spec:
    key: str
    option: str
    attr: str
    low: int
    high: int
    unit: str
    mode: NumberMode
    step: int = 1


SPECS = (
    _Spec("dim_after", OPT_DIM_AFTER, "dim_after_s", 5, 600, UnitOfTime.SECONDS, NumberMode.BOX),
    _Spec("off_after", OPT_OFF_AFTER, "off_after_s", 0, 3600, UnitOfTime.SECONDS, NumberMode.BOX, 5),
    _Spec("wifi_off_after", OPT_WIFI_OFF_AFTER, "wifi_off_after_min", 0, 1440, UnitOfTime.MINUTES,
          NumberMode.BOX, 5),
    _Spec("dim_level", OPT_DIM_LEVEL, "dim_level", 1, 50, PERCENTAGE, NumberMode.SLIDER),
    _Spec("active_level", OPT_ACTIVE_LEVEL, "active_level", 10, 100, PERCENTAGE, NumberMode.SLIDER),
    _Spec("volume_step", OPT_VOLUME_STEP, "volume_step", 1, 20, PERCENTAGE, NumberMode.SLIDER),
    _Spec("brightness_step", OPT_BRIGHTNESS_STEP, "brightness_step", 1, 25, PERCENTAGE, NumberMode.SLIDER),
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities(KnobNumber(entry.runtime_data, spec) for spec in SPECS)


class KnobNumber(KnobSettingEntity, NumberEntity):
    def __init__(self, coordinator, spec: _Spec) -> None:
        super().__init__(coordinator, spec.key)
        self._spec = spec
        self._attr_native_min_value = spec.low
        self._attr_native_max_value = spec.high
        self._attr_native_unit_of_measurement = spec.unit
        self._attr_mode = spec.mode
        self._attr_native_step = spec.step

    @property
    def native_value(self) -> int:
        return getattr(self.coordinator.settings, self._spec.attr)

    async def async_set_native_value(self, value: float) -> None:
        stepped = round(value / self._spec.step) * self._spec.step
        clamped = max(self._spec.low, min(self._spec.high, stepped))
        await self.coordinator.async_update_settings(**{self._spec.option: clamped})
