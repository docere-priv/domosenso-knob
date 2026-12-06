"""A switch per screen (SPEC-059 amendment 26): each screen Home Assistant has with the screen
contract is a Screen app on the knob's ring while its switch is on. On by default, a screen found
later too; the ones switched off are stored (const.OPT_SCREENS_OFF), so a screen that comes back
keeps its choice. A screen that is gone keeps its switch, unavailable."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import slugify

from .const import DOMAIN
from .entity import KnobSettingEntity

SCREEN_SWITCH_KEY = "screen_app"


def screen_switch_unique_id(device_id: str, sensor: str) -> str:
    return f"{device_id}_screen_{sensor}"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    known: set[str] = set()
    # The switches registered before: a screen gone since keeps its switch, unavailable.
    registry = er.async_get(hass)
    prefix = screen_switch_unique_id(coordinator.device_id, "")
    remembered = {e.unique_id[len(prefix):] for e in er.async_entries_for_config_entry(registry, entry.entry_id)
                  if e.domain == "switch" and e.platform == DOMAIN and e.unique_id.startswith(prefix)}

    @callback
    def add_new() -> None:
        found: dict[str, str | None] = {s["entity"]: s["label"] for s in coordinator.found_screens()}
        for sensor in remembered:
            found.setdefault(sensor, None)
        new = [KnobScreenSwitch(coordinator, sensor, label) for sensor, label in sorted(found.items())
               if sensor not in known]
        known.update(e.sensor for e in new)
        if new:
            async_add_entities(new)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


class KnobScreenSwitch(KnobSettingEntity, SwitchEntity):
    _attr_icon = "mdi:monitor"

    def __init__(self, coordinator, sensor: str, label: str | None) -> None:
        super().__init__(coordinator, SCREEN_SWITCH_KEY)
        self.sensor = sensor
        self._attr_unique_id = screen_switch_unique_id(coordinator.device_id, sensor)
        self._attr_translation_placeholders = {"label": label or sensor}
        # switch.<knob>_screen_<prefix>, the prefix of the screen's sensor.<prefix>_screen (a
        # suggestion: the registry keeps an id it already has).
        device = coordinator.device
        knob = slugify((device.name_by_user or device.name) if device else "") or "knob"
        screen = sensor.removeprefix("sensor.").removesuffix("_screen")
        self.entity_id = f"switch.{knob}_screen_{screen}"

    @property
    def available(self) -> bool:
        return any(s["entity"] == self.sensor for s in self.coordinator.found_screens())

    @property
    def is_on(self) -> bool:
        return self.coordinator.screen_on(self.sensor)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        # The settings card names the switch by the screen's label and shows its app's colour (`tint`,
        # while the screen is an app on the knob's ring).
        tint = next((s["tint"] for s in self.coordinator.model.get("screens", ()) if s["entity"] == self.sensor), None)
        return {"screen": self.sensor, "tint": tint}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_screen_on(self.sensor, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_screen_on(self.sensor, False)
