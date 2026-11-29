"""The radar link: a presence sensor switches the knob's screen on and off. Invented names only."""
from datetime import timedelta

import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.domosenso_knob.const import RADAR_AWAY_S

from .knob_env import go_online, make_setup

RADAR = "binary_sensor.lounge_presence"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
async def setup(hass):
    ctx = await make_setup(hass)
    hass.states.async_set(RADAR, "on", {"device_class": "presence"})
    await go_online(ctx)
    await ctx.entry.runtime_data.async_update_store({"radar": {"enabled": True, "entity_id": RADAR}})
    await hass.async_block_till_done()
    ctx.knob.clear()
    return ctx


def screens(ctx):
    return [data for kind, data in ctx.knob.calls if kind == "set_screen"]


async def later(hass, freezer, seconds):
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_radar_away_then_back_sends_off_then_on(setup, freezer):
    hass = setup.hass
    hass.states.async_set(RADAR, "off")
    await hass.async_block_till_done()
    assert screens(setup) == []  # not yet: off has to last
    await later(hass, freezer, RADAR_AWAY_S + 1)
    assert screens(setup) == ["off"]
    hass.states.async_set(RADAR, "on")
    await hass.async_block_till_done()
    assert screens(setup) == ["off", "on"]


async def test_radar_that_flaps_while_someone_sits_sends_nothing(setup, freezer):
    """A sensor off for a minute between two ons: no screen off, no wake."""
    hass = setup.hass
    for _ in range(5):
        hass.states.async_set(RADAR, "off")
        await hass.async_block_till_done()
        await later(hass, freezer, 60)
        hass.states.async_set(RADAR, "on")
        await hass.async_block_till_done()
        await later(hass, freezer, 120)
    await later(hass, freezer, RADAR_AWAY_S + 1)
    assert screens(setup) == []


async def test_radar_disabled_while_off_pending_sends_nothing(setup, freezer):
    hass = setup.hass
    hass.states.async_set(RADAR, "off")
    await hass.async_block_till_done()
    await setup.entry.runtime_data.async_update_store({"radar": {"enabled": False}})
    setup.knob.clear()
    await later(hass, freezer, RADAR_AWAY_S + 1)
    assert screens(setup) == []


async def test_radar_unavailable_keeps_screen_on(setup):
    hass = setup.hass
    for state in ("unavailable", "unknown"):
        hass.states.async_set(RADAR, state)
        await hass.async_block_till_done()
    hass.states.async_remove(RADAR)
    await hass.async_block_till_done()
    assert screens(setup) == []
    hass.states.async_set(RADAR, "on")
    await hass.async_block_till_done()
    assert screens(setup) == ["on"]


async def test_radar_disabled_sends_nothing(setup):
    hass = setup.hass
    await setup.entry.runtime_data.async_update_store({"radar": {"enabled": False}})
    setup.knob.clear()
    hass.states.async_set(RADAR, "off")
    await hass.async_block_till_done()
    assert screens(setup) == []


async def test_radar_back_from_unavailable_does_not_switch_off(setup, freezer):
    """Only a real on -> off switches the screen off: a sensor coming back as off says nothing."""
    hass = setup.hass
    for state in ("unavailable", "off", "unknown", "off"):
        hass.states.async_set(RADAR, state)
        await hass.async_block_till_done()
    assert screens(setup) == []
    hass.states.async_set(RADAR, "on")
    await hass.async_block_till_done()
    hass.states.async_set(RADAR, "off")
    await later(hass, freezer, RADAR_AWAY_S + 1)
    assert screens(setup) == ["on", "off"]
