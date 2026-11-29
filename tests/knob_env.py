"""The test home every integration test starts from: an ESPHome knob device with one entity of its
own, in a lounge with a speaker and a light, the knob's ESPHome actions mocked. Invented names only."""
import json
from datetime import timedelta

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.domosenso_knob.const import DOMAIN, EVENT_INPUT

NODE = "knob_one"  # the device's node name "knob-one", as HA's ESPHome integration names actions
SPEAKER = "media_player.lounge_speaker"
LAMP = "light.lounge"


class Knob:
    """The mocked device: every call of an esphome.knob_one_knob_* action, in order."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.calls: list[tuple[str, dict]] = []
        for suffix, var in (("set_model", "model"), ("set_values", "values"),
                            ("set_settings", "settings"), ("set_screen", "mode")):
            hass.services.async_register("esphome", f"{NODE}_knob_{suffix}", self._handler(suffix, var))

    def _handler(self, suffix, var):
        async def handle(call: ServiceCall) -> None:
            self.calls.append((suffix, json.loads(call.data[var]) if var != "mode" else call.data[var]))
        return handle

    def kinds(self) -> list[str]:
        return [c[0] for c in self.calls]

    def last(self, suffix):
        return next(data for kind, data in reversed(self.calls) if kind == suffix)

    def clear(self) -> None:
        self.calls.clear()


class Ctx:
    pass


async def make_setup(hass: HomeAssistant, *, options: dict | None = None, before=None, in_lounge: bool = True) -> Ctx:
    """The test home, set up. `options`: the knob entry's options; `before(hass, entry, device)`:
    runs after the entry is added and before it is set up; `in_lounge`: the knob's device is in the
    lounge (its room), else in no area."""
    # The integration depends on esphome and frontend; their setup is not under test.
    hass.config.components.update({"esphome", "frontend"})
    esphome_entry = MockConfigEntry(domain="esphome", data={"device_name": "knob-one", "host": "10.0.0.9"},
                                    unique_id="aa:bb:cc:dd:ee:ff")
    esphome_entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=esphome_entry.entry_id,
        connections={(dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:dd:ee:ff")},
        name="Knob one", manufacturer="domosenso", model="knob")
    battery = er.async_get(hass).async_get_or_create(
        "sensor", "esphome", "aa:bb:cc:dd:ee:ff-battery", config_entry=esphome_entry, device_id=device.id)
    hass.states.async_set(battery.entity_id, "unavailable")

    lounge = ar.async_get(hass).async_create("Lounge")
    if in_lounge:
        device = dr.async_get(hass).async_update_device(device.id, area_id=lounge.id)
    ents = er.async_get(hass)
    for domain, object_id in (("media_player", "lounge_speaker"), ("light", "lounge")):
        entry = ents.async_get_or_create(domain, "demo", object_id, suggested_object_id=object_id)
        ents.async_update_entity(entry.entity_id, area_id=lounge.id)
    hass.states.async_set(SPEAKER, "playing", {"volume_level": 0.3, "media_title": "Song A",
                                               "friendly_name": "Lounge speaker"})
    hass.states.async_set(LAMP, "on", {"brightness": 128, "friendly_name": "Lounge"})

    knob = Knob(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={"device_id": device.id}, options=options or {},
                            unique_id=device.id, title="Knob one")
    entry.add_to_hass(hass)
    if before is not None:
        before(hass, entry, device)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    ctx = Ctx()
    ctx.hass, ctx.knob, ctx.entry, ctx.device, ctx.battery, ctx.lounge = (
        hass, knob, entry, device, battery.entity_id, lounge)
    return ctx


async def go_online(ctx):
    ctx.hass.states.async_set(ctx.battery, "3.9")
    await ctx.hass.async_block_till_done()


async def go_offline(ctx):
    ctx.hass.states.async_set(ctx.battery, "unavailable")
    await ctx.hass.async_block_till_done()


async def later(hass, seconds=0.3):
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await hass.async_block_till_done()


async def focus(ctx, area, view):
    ctx.hass.bus.async_fire(EVENT_INPUT, {"device_id": ctx.device.id, "knob": "knob-one", "area": area,
                                          "view": view, "kind": "focus", "target": "", "value": "0"})
    await ctx.hass.async_block_till_done()
