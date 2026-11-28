"""The radar link: a presence sensor switches the knob's screen on and off. Invented names only."""
import pytest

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


async def test_radar_on_off_sends_screen(setup):
    hass = setup.hass
    hass.states.async_set(RADAR, "off")
    await hass.async_block_till_done()
    hass.states.async_set(RADAR, "on")
    await hass.async_block_till_done()
    assert screens(setup) == ["off", "on"]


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


async def test_radar_back_from_unavailable_does_not_switch_off(setup):
    """Only a real on -> off switches the screen off: a sensor coming back as off says nothing."""
    hass = setup.hass
    for state in ("unavailable", "off", "unknown", "off"):
        hass.states.async_set(RADAR, state)
        await hass.async_block_till_done()
    assert screens(setup) == []
    hass.states.async_set(RADAR, "on")
    await hass.async_block_till_done()
    hass.states.async_set(RADAR, "off")
    await hass.async_block_till_done()
    assert screens(setup) == ["on", "off"]
