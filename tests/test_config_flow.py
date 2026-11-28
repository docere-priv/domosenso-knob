"""The config flow lists the ESPHome devices whose project is domosenso.knob (invented names)."""
import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.domosenso_knob.const import DOMAIN


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations, hass):
    # The integration depends on esphome and frontend; their setup is not under test.
    hass.config.components.update({"esphome", "frontend"})
    yield


def esphome_device(hass, mac, name, manufacturer="domosenso", model="knob"):
    entry = MockConfigEntry(domain="esphome", data={"device_name": name.lower().replace(" ", "-")}, unique_id=mac)
    entry.add_to_hass(hass)
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, connections={(dr.CONNECTION_NETWORK_MAC, mac)},
        name=name, manufacturer=manufacturer, model=model)


async def start(hass):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})


async def test_flow_lists_knobs_only(hass: HomeAssistant):
    knob = esphome_device(hass, "aa:00:00:00:00:01", "Knob one")
    esphome_device(hass, "aa:00:00:00:00:02", "Gate remote", manufacturer="domosenso", model="gate-remote")
    esphome_device(hass, "aa:00:00:00:00:03", "Plain board", manufacturer="espressif", model="esp32")
    result = await start(hass)
    assert result["type"] is FlowResultType.FORM
    selector = result["data_schema"].schema["device_id"]
    assert [o["value"] for o in selector.config["options"]] == [knob.id]


async def test_flow_creates_entry(hass: HomeAssistant):
    knob = esphome_device(hass, "aa:00:00:00:00:01", "Knob one")
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"device_id": knob.id})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Knob one"
    assert result["data"] == {"device_id": knob.id}
    assert result["result"].unique_id == knob.id


async def test_flow_without_knob_aborts(hass: HomeAssistant):
    esphome_device(hass, "aa:00:00:00:00:03", "Plain board", manufacturer="espressif", model="esp32")
    result = await start(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices"


async def test_flow_skips_configured_knob(hass: HomeAssistant):
    knob = esphome_device(hass, "aa:00:00:00:00:01", "Knob one")
    MockConfigEntry(domain=DOMAIN, unique_id=knob.id, data={"device_id": knob.id}).add_to_hass(hass)
    result = await start(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices"


async def test_flow_uses_no_deprecated_registry_access(hass: HomeAssistant, caplog):
    """HA 2026.9 reports `device_registry.devices` used as a mapping; it breaks in 2027.9."""
    esphome_device(hass, "aa:00:00:00:00:01", "Knob one")
    await start(hass)
    assert "deprecated" not in caplog.text
