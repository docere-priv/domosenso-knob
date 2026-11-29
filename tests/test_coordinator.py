"""KnobCoordinator against a Home Assistant test instance, with the knob's ESPHome actions mocked.

Invented names only.
"""

from unittest.mock import patch

import pytest
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.domosenso_knob.const import DOMAIN, EVENT_INPUT
from custom_components.domosenso_knob.coordinator import audio_boards

from .knob_env import LAMP, NODE, SPEAKER, focus, go_offline, go_online, later, make_setup


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
async def setup(hass):
    return await make_setup(hass)


async def test_offline_device_gets_nothing(setup):
    assert setup.knob.calls == []


async def test_connect_sends_model_settings_values(setup):
    await go_online(setup)
    assert setup.knob.kinds() == ["set_model", "set_settings", "set_values"]
    model, settings, values = (c[1] for c in setup.knob.calls)
    assert model["v"] == 2 and model["room"] == {"id": setup.lounge.id, "label": "Lounge", "climate": False}
    assert model["apps"] == ["media", "light", "home"]
    assert model["home"] == [{"id": "_home", "label": "Apartment"}]
    assert model["media"]["entity"] == SPEAKER
    assert settings["dim_after_s"] == 20 and settings["start_view"] == "last"
    assert (settings["active_level"], settings["volume_step"], settings["brightness_step"]) == (40, 1, 5)
    assert values["area"] == "_home" and "overview" in values


async def test_reconnect_resends_model(setup):
    await go_online(setup)
    setup.knob.clear()
    await go_offline(setup)
    assert setup.knob.calls == []
    await go_online(setup)
    assert setup.knob.kinds() == ["set_model", "set_settings", "set_values"]


async def test_reconnect_waits_for_actions(setup):
    """After a Home Assistant restart the entities can be back before the actions are registered."""
    hass = setup.hass
    hass.services.async_remove("esphome", f"{NODE}_knob_set_model")
    await go_online(setup)
    assert setup.knob.calls == []
    hass.services.async_register("esphome", f"{NODE}_knob_set_model", setup.knob._handler("set_model", "model"))
    await hass.async_block_till_done()
    assert setup.knob.kinds() == ["set_model", "set_settings", "set_values"]


async def test_focus_pushes_values(setup):
    await go_online(setup)
    setup.knob.clear()
    await focus(setup, setup.lounge.id, "media")
    assert setup.knob.kinds() == ["set_values"]
    assert setup.knob.last("set_values")["media"] == {
        "state": "playing", "title": "Song A", "volume": 30}


async def test_state_change_pushes_values_debounced(setup):
    hass = setup.hass
    await go_online(setup)
    await focus(setup, setup.lounge.id, "media")
    await later(hass, 1)
    setup.knob.clear()
    for level in (0.31, 0.32, 0.33):  # three changes within 100 ms
        hass.states.async_set(SPEAKER, "playing", {"volume_level": level, "media_title": "Song A"})
    await hass.async_block_till_done()
    assert setup.knob.calls == []
    await later(hass, 0.3)
    assert setup.knob.kinds() == ["set_values"]
    assert setup.knob.last("set_values")["media"]["volume"] == 33


async def test_change_of_other_entity_pushes_nothing(setup):
    hass = setup.hass
    await go_online(setup)
    await later(hass, 1)
    setup.knob.clear()
    hass.states.async_set("sensor.unrelated", "5")
    await hass.async_block_till_done()
    await later(hass, 1)
    assert setup.knob.calls == []


async def test_registry_change_resends_model(setup):
    hass = setup.hass
    await go_online(setup)
    await later(hass, 1)
    setup.knob.clear()
    ar.async_get(hass).async_update(setup.lounge.id, name="Den")
    await hass.async_block_till_done()
    await later(hass, 0.3)
    assert "set_model" in setup.knob.kinds()
    assert setup.knob.last("set_model")["room"]["label"] == "Den"


async def test_removed_light_resends_model(setup):
    hass = setup.hass
    await go_online(setup)
    await later(hass, 1)
    setup.knob.clear()
    er.async_get(hass).async_remove(LAMP)
    hass.states.async_remove(LAMP)
    await hass.async_block_till_done()
    await later(hass, 0.3)
    model = setup.knob.last("set_model")
    assert "light" not in model and model["apps"] == ["media", "home"]


async def test_event_calls_service(setup):
    hass = setup.hass
    volume = async_mock_service(hass, "media_player", "volume_set")
    await go_online(setup)
    hass.bus.async_fire(EVENT_INPUT, {"device_id": setup.device.id, "knob": "knob-one",
                                      "area": setup.lounge.id, "view": "media", "kind": "turn",
                                      "target": "", "value": "42"})
    await hass.async_block_till_done()
    assert len(volume) == 1
    assert volume[0].data == {"entity_id": SPEAKER, "volume_level": 0.42}


async def test_event_of_other_device_is_ignored(setup):
    hass = setup.hass
    volume = async_mock_service(hass, "media_player", "volume_set")
    await go_online(setup)
    hass.bus.async_fire(EVENT_INPUT, {"device_id": "another-device", "knob": "knob-two",
                                      "area": setup.lounge.id, "view": "media", "kind": "turn",
                                      "target": "", "value": "42"})
    await hass.async_block_till_done()
    assert volume == []


async def test_settings_change_resends_settings(setup):
    hass = setup.hass
    await go_online(setup)
    setup.knob.clear()
    await hass.services.async_call("number", "set_value", {"entity_id": "number.knob_one_dim_after",
                                                           "value": 45}, blocking=True)
    await hass.async_block_till_done()
    assert setup.knob.kinds() == ["set_settings"]
    assert setup.knob.last("set_settings")["dim_after_s"] == 45
    assert setup.entry.options["dim_after_s"] == 45
    assert hass.states.get("number.knob_one_dim_after").state == "45"


async def test_start_view_options_follow_model(setup):
    hass = setup.hass
    await go_online(setup)
    state = hass.states.get("select.knob_one_start_view")
    assert state.attributes["options"] == ["last", "launcher", "app:media", "app:light", "app:home"]
    await hass.services.async_call("select", "select_option", {"entity_id": "select.knob_one_start_view",
                                                               "option": "app:light"},
                                   blocking=True)
    assert setup.knob.last("set_settings")["start_view"] == "app:light"
    # A wake into the Light app: the knob gets the room's light values.
    await go_offline(setup)
    await go_online(setup)
    assert (setup.knob.last("set_values")["area"], setup.knob.last("set_values")["view"]) == (setup.lounge.id, "light")


@pytest.mark.parametrize("old", ["mode:media", "_home", "lounge/light"])
async def test_v1_start_view_reads_as_last(hass, old):
    ctx = await make_setup(hass, options={"start_view": old})
    assert hass.states.get("select.knob_one_start_view").state == "last"
    await go_online(ctx)
    assert ctx.knob.last("set_settings")["start_view"] == "last"
    assert ctx.knob.last("set_settings")["v"] == 2


async def test_start_view_launcher_sends_launcher_values(hass):
    ctx = await make_setup(hass, options={"start_view": "launcher"})
    await go_online(ctx)
    values = ctx.knob.last("set_values")
    assert (values["area"], values["view"]) == (ctx.lounge.id, "launcher")
    assert values["media"]["volume"] == 30 and values["light"]["targets"][0]["on"] is True
    assert values["summary"]["media"] == {"state": "playing", "title": "Song A"}


async def test_knob_without_area_gets_home_only(hass):
    ctx = await make_setup(hass, in_lounge=False)
    await go_online(ctx)
    model = ctx.knob.last("set_model")
    assert model["room"] is None and model["apps"] == ["home"]
    assert [e["id"] for e in model["home"]] == ["_home", ctx.lounge.id]
    assert ctx.knob.last("set_values")["area"] == "_home"


async def test_unload(setup):
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)


async def test_pocket_store_not_assigned_area_resends_model(hass):
    from homeassistant.components.frontend.storage import async_system_store
    # A knob in no area: the lounge is one of Home's rooms.
    setup = await make_setup(hass, in_lounge=False)
    await go_online(setup)
    await later(hass, 1)
    setup.knob.clear()
    store = await async_system_store(hass)
    await store.async_set_item("domosenso-pocket-home", {"areas": {setup.lounge.id: {"type": "none"}}})
    await hass.async_block_till_done()
    await later(hass, 0.3)
    assert [e["id"] for e in setup.knob.last("set_model")["home"]] == ["_home"]


async def test_pocket_store_failure_logs_once(hass, caplog):
    from unittest.mock import patch

    from custom_components.domosenso_knob.coordinator import KnobCoordinator
    entry = MockConfigEntry(domain=DOMAIN, data={"device_id": "missing"})
    coordinator = KnobCoordinator(hass, entry)
    with patch("homeassistant.components.frontend.storage.async_system_store", side_effect=OSError("boom")):
        assert await coordinator._async_load_store() is None
        assert await coordinator._async_load_store() is None
    notes = [r for r in caplog.records if "home store" in r.getMessage()]
    assert len(notes) == 1 and notes[0].levelname == "INFO"


def turn(ctx, value="42"):
    ctx.hass.bus.async_fire(EVENT_INPUT, {"device_id": ctx.device.id, "knob": "knob-one",
                                          "area": ctx.lounge.id, "view": "media", "kind": "turn",
                                          "target": "", "value": value})


async def test_invalid_service_data_is_logged_not_raised(setup, caplog):
    import voluptuous as vol
    hass = setup.hass

    async def refuse(call):
        raise vol.Invalid("bad volume")

    hass.services.async_register("media_player", "volume_set", refuse)
    await go_online(setup)
    turn(setup)
    await hass.async_block_till_done()
    notes = [r for r in caplog.records if "volume_set" in r.getMessage()]
    assert notes and notes[0].levelname == "WARNING"


async def test_failed_push_warns_once_per_connection(setup, caplog):
    from homeassistant.exceptions import HomeAssistantError
    hass = setup.hass

    async def fail(call):
        raise HomeAssistantError("knob busy")

    hass.services.async_register("esphome", f"{NODE}_knob_set_values", fail)

    def warnings():
        return [r for r in caplog.records if r.levelname == "WARNING" and "knob_set_values" in r.getMessage()]

    await go_online(setup)
    await focus(setup, setup.lounge.id, "media")
    await focus(setup, setup.lounge.id, "light")
    assert len(warnings()) == 1
    await go_offline(setup)
    await go_online(setup)
    assert len(warnings()) == 2


async def test_unload_cancels_pending_calls(setup):
    import asyncio
    hass = setup.hass
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def slow(call):
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    hass.services.async_register("media_player", "volume_set", slow)
    await go_online(setup)
    turn(setup)
    await started.wait()
    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    await hass.async_block_till_done()
    assert cancelled.is_set()


async def test_coordinator_logs_each_cut_once(setup, caplog):
    hass = setup.hass
    for i in range(26):
        entry = er.async_get(hass).async_get_or_create("scene", "demo", f"lounge_{i}")
        er.async_get(hass).async_update_entity(entry.entity_id, area_id=setup.lounge.id)
        hass.states.async_set(entry.entity_id, "unknown", {"friendly_name": f"Scene {i}"})
    await go_online(setup)
    for _ in range(3):
        ar.async_get(hass).async_update(setup.lounge.id, name=f"Lounge {_}")
        await hass.async_block_till_done()
        await later(hass, 0.3)
    notes = [r for r in caplog.records if "firmware limit" in r.getMessage()]
    assert len(notes) == 1 and "26 cut to 24" in notes[0].getMessage()


def hello(ctx):
    ctx.hass.bus.async_fire(EVENT_INPUT, {"device_id": ctx.device.id, "knob": "knob-one", "area": "",
                                          "view": "", "kind": "hello", "target": "2", "value": 0})


async def test_hello_resends_model_when_already_connected(setup):
    """A knob with deep sleep stays available across a reboot: only its hello shows the reconnect."""
    await go_online(setup)
    await focus(setup, setup.lounge.id, "media")
    await later(setup.hass, 3)
    setup.knob.clear()
    hello(setup)
    await setup.hass.async_block_till_done()
    assert setup.knob.kinds() == ["set_model", "set_settings", "set_values"]
    assert setup.knob.calls[0][1]["v"] == 2


async def test_hello_connects_a_knob_whose_entities_are_unavailable(setup):
    hello(setup)
    await setup.hass.async_block_till_done()
    assert setup.knob.kinds() == ["set_model", "set_settings", "set_values"]
    assert setup.entry.runtime_data.connected


async def test_duplicate_hello_debounced(setup):
    await go_online(setup)
    setup.knob.clear()
    hello(setup)
    await setup.hass.async_block_till_done()
    hello(setup)  # the same connection, said twice
    await setup.hass.async_block_till_done()
    assert setup.knob.kinds() == ["set_model", "set_settings", "set_values"]
    setup.knob.clear()
    with patch.object(setup.hass.loop, "time", return_value=setup.hass.loop.time() + 2.5):
        hello(setup)  # a retry 30 s later on the knob: a new hello
        await setup.hass.async_block_till_done()
    assert setup.knob.kinds() == ["set_model", "set_settings", "set_values"]


async def test_hello_of_other_knob_is_ignored(setup):
    await go_online(setup)
    setup.knob.clear()
    setup.hass.bus.async_fire(EVENT_INPUT, {"device_id": "another-device", "knob": "knob-two", "area": "",
                                            "view": "", "kind": "hello", "target": "2", "value": 0})
    await setup.hass.async_block_till_done()
    assert setup.knob.calls == []


async def test_sound_discovery_iterates_the_device_registry(setup, monkeypatch):
    """audio_boards walks the registry by iterating it, never through the deprecated mapping
    (`devices.values()`, `devices[id]`, `id in devices`)."""
    hass = setup.hass
    board_entry = MockConfigEntry(domain="esphome", data={"device_name": "audio-den"}, unique_id="11:22:33:44:55:66")
    board_entry.add_to_hass(hass)
    board = dr.async_get(hass).async_get_or_create(
        config_entry_id=board_entry.entry_id, connections={(dr.CONNECTION_NETWORK_MAC, "11:22:33:44:55:66")},
        name="Audio den", manufacturer="domosenso", model="audio-sensor")
    dr.async_get(hass).async_update_device(board.id, area_id=setup.lounge.id)
    used: list[str] = []
    monkeypatch.setattr(dr._DeprecatedDeviceRegistryItemsView, "_report_deprecated_use",
                        lambda self: used.append("mapping"))
    assert audio_boards(hass) == {setup.lounge.id: [{"level": None, "node": "audio-den"}]}
    await go_online(setup)
    await later(hass, 1)
    assert used == []


async def test_coordinator_uses_no_deprecated_registry_access(setup, caplog):
    await go_online(setup)
    await later(setup.hass, 1)
    assert "deprecated" not in caplog.text


ROOMS = "sensor.knob_home_rooms"
TV_PLAYER = "media_player.lounge_virtual"  # a player with no Home Assistant area


async def test_rooms_sensor_names_player_outside_area(setup, caplog):
    hass = setup.hass
    hass.states.async_set(TV_PLAYER, "playing", {"volume_level": 0.5, "friendly_name": "Lounge TV"})
    await go_online(setup)
    await later(hass, 1)
    setup.knob.clear()
    hass.states.async_set(ROOMS, "1", {"rooms": [
        {"id": setup.lounge.id, "name": {"en": "Lounge"}, "media": [TV_PLAYER]}]})
    await hass.async_block_till_done()
    await later(hass, 0.3)
    assert setup.knob.last("set_model")["media"]["entity"] == TV_PLAYER
    assert any("knob_home_rooms" in r.getMessage() and r.levelname == "INFO" for r in caplog.records)


async def test_rooms_sensor_area_maps_room_onto_area(setup):
    hass = setup.hass
    hass.states.async_set(TV_PLAYER, "playing", {"volume_level": 0.5})
    hass.states.async_set(ROOMS, "1", {"rooms": [
        {"id": "front_room", "area": setup.lounge.id, "name": {"en": "Front room"}, "media": TV_PLAYER}]})
    await go_online(setup)
    assert setup.knob.last("set_model")["media"]["entity"] == TV_PLAYER


async def test_rooms_sensor_invalid_falls_back_and_logs_once(setup, caplog):
    hass = setup.hass
    await go_online(setup)
    await later(hass, 1)
    for value in ("not a list", [{"name": "no id"}]):
        hass.states.async_set(ROOMS, "1", {"rooms": value})
        await hass.async_block_till_done()
        await later(hass, 0.3)
    notes = [r for r in caplog.records if "knob_home_rooms" in r.getMessage() and "not valid" in r.getMessage()]
    assert len(notes) == 1 and notes[0].levelname == "INFO"
    assert setup.knob.last("set_model")["media"]["entity"] == SPEAKER


async def test_active_level_change_resends_settings(setup):
    hass = setup.hass
    state = hass.states.get("number.knob_one_active_brightness")
    assert state.state == "40"
    assert (state.attributes["min"], state.attributes["max"], state.attributes["step"]) == (10, 100, 1)
    await go_online(setup)
    setup.knob.clear()
    await hass.services.async_call("number", "set_value", {"entity_id": "number.knob_one_active_brightness",
                                                           "value": 55}, blocking=True)
    assert setup.knob.kinds() == ["set_settings"]
    assert setup.knob.last("set_settings")["active_level"] == 55
    assert setup.entry.options["active_level"] == 55


@pytest.mark.parametrize("area", [5, ["lounge"], {"id": "lounge"}])
def test_rooms_with_non_string_area_are_invalid(area):
    from custom_components.domosenso_knob.coordinator import rooms_from_attribute
    assert rooms_from_attribute([{"id": "lounge", "area": area}]) is None
    assert rooms_from_attribute([{"id": "lounge", "area": "den"}, {"id": "hall"}]) is not None


@pytest.mark.parametrize(("entity", "option", "default", "low", "high", "value"), [
    ("number.knob_one_volume_step", "volume_step", 1, 1, 20, 3),
    ("number.knob_one_brightness_step", "brightness_step", 5, 1, 25, 10),
])
async def test_step_change_resends_settings(setup, entity, option, default, low, high, value):
    hass = setup.hass
    state = hass.states.get(entity)
    assert state.state == str(default)
    assert (state.attributes["min"], state.attributes["max"]) == (low, high)  # the firmware's clamps
    await go_online(setup)
    setup.knob.clear()
    await hass.services.async_call("number", "set_value", {"entity_id": entity, "value": value}, blocking=True)
    assert setup.knob.kinds() == ["set_settings"]
    assert setup.knob.last("set_settings")[option] == value
    assert setup.entry.options[option] == value
    assert hass.states.get(entity).state == str(value)


async def test_step_is_kept_across_a_reload(setup):
    hass = setup.hass
    await hass.services.async_call("number", "set_value", {"entity_id": "number.knob_one_volume_step",
                                                           "value": 4}, blocking=True)
    assert await hass.config_entries.async_reload(setup.entry.entry_id)
    await hass.async_block_till_done()
    await go_online(setup)
    assert setup.knob.last("set_settings")["volume_step"] == 4


async def test_equal_values_are_not_pushed_again(setup):
    hass = setup.hass
    await go_online(setup)
    await focus(setup, setup.lounge.id, "media")
    await later(hass, 1)
    setup.knob.clear()
    # An attribute the values do not carry: the same payload, nothing sent.
    hass.states.async_set(SPEAKER, "playing", {"volume_level": 0.3, "media_title": "Song A",
                                               "friendly_name": "Lounge speaker", "media_position": 12})
    await hass.async_block_till_done()
    await later(hass, 0.3)
    assert setup.knob.calls == []
    # A focus event clears the memory: the knob gets the values again.
    await focus(setup, setup.lounge.id, "media")
    assert setup.knob.kinds() == ["set_values"]


async def test_reconnect_pushes_values_again(setup):
    hass = setup.hass
    await go_online(setup)
    await later(hass, 1)
    await go_offline(setup)
    setup.knob.clear()
    await go_online(setup)
    assert setup.knob.kinds() == ["set_model", "set_settings", "set_values"]


async def test_value_change_does_not_rebuild_model(setup):
    hass = setup.hass
    coordinator = setup.entry.runtime_data
    await go_online(setup)
    await focus(setup, setup.lounge.id, "media")
    await later(hass, 1)
    builds = []
    original = coordinator._build_model
    coordinator._build_model = lambda: builds.append(1) or original()
    setup.knob.clear()
    hass.states.async_set(SPEAKER, "playing", {"volume_level": 0.4, "media_title": "Song A",
                                               "friendly_name": "Lounge speaker"})
    await hass.async_block_till_done()
    await later(hass, 0.3)
    assert setup.knob.kinds() == ["set_values"] and builds == []


async def test_player_going_unavailable_resends_model(setup):
    hass = setup.hass
    await go_online(setup)
    await focus(setup, setup.lounge.id, "media")
    await later(hass, 1)
    setup.knob.clear()
    hass.states.async_set(SPEAKER, "unavailable", {"friendly_name": "Lounge speaker"})
    await hass.async_block_till_done()
    await later(hass, 0.3)
    assert "set_model" in setup.knob.kinds()
    assert "media" not in setup.knob.last("set_model")


def test_changes_model():
    from homeassistant.core import State

    from custom_components.domosenso_knob.coordinator import changes_model
    on = State(LAMP, "on", {"brightness": 10, "friendly_name": "Lounge"})
    assert not changes_model(on, State(LAMP, "on", {"brightness": 200, "friendly_name": "Lounge"}))
    assert not changes_model(on, State(LAMP, "off", {"friendly_name": "Lounge"}))
    assert changes_model(on, State(LAMP, "unavailable", {"friendly_name": "Lounge"}))
    assert changes_model(on, State(LAMP, "on", {"brightness": 10, "friendly_name": "Den"}))
    assert changes_model(on, None) and changes_model(None, on)


async def test_turn_clears_values_dedupe(setup):
    """After a local turn the knob shows its own value: the next push goes out even when it equals
    the last one sent, so a correction (the player refused or clamped) reaches the knob."""
    hass = setup.hass
    async_mock_service(hass, "media_player", "volume_set")  # the player does not move
    await go_online(setup)
    await focus(setup, setup.lounge.id, "media")
    await later(hass, 1)
    setup.knob.clear()
    turn(setup, "55")
    await hass.async_block_till_done()
    hass.states.async_set(SPEAKER, "playing", {"volume_level": 0.3, "media_title": "Song A",
                                               "friendly_name": "Lounge speaker", "media_position": 3})
    await hass.async_block_till_done()
    await later(hass, 0.3)
    assert setup.knob.kinds() == ["set_values"]
    assert setup.knob.last("set_values")["media"]["volume"] == 30


async def test_off_after_default_in_connect_payload(setup):
    state = setup.hass.states.get("number.knob_one_off_after")
    assert state.state == "60"
    assert (state.attributes["min"], state.attributes["max"], state.attributes["step"]) == (0, 3600, 5)
    await go_online(setup)
    assert setup.knob.last("set_settings")["off_after_s"] == 60


async def test_off_after_change_resends_settings_and_persists(setup):
    hass = setup.hass
    await go_online(setup)
    setup.knob.clear()
    await hass.services.async_call("number", "set_value", {"entity_id": "number.knob_one_off_after",
                                                           "value": 0}, blocking=True)
    assert setup.knob.kinds() == ["set_settings"]
    assert setup.knob.last("set_settings")["off_after_s"] == 0  # 0: never off
    assert setup.entry.options["off_after_s"] == 0
    await hass.services.async_call("number", "set_value", {"entity_id": "number.knob_one_off_after",
                                                           "value": 120}, blocking=True)
    assert await hass.config_entries.async_reload(setup.entry.entry_id)
    await hass.async_block_till_done()
    await go_offline(setup)
    await go_online(setup)
    assert setup.knob.last("set_settings")["off_after_s"] == 120
    assert hass.states.get("number.knob_one_off_after").state == "120"


async def test_wifi_off_after_default_change_and_reload(setup):
    hass = setup.hass
    state = hass.states.get("number.knob_one_wi_fi_off_after")
    assert state.state == "60" and state.attributes["unit_of_measurement"] == "min"
    assert (state.attributes["min"], state.attributes["max"], state.attributes["step"]) == (0, 1440, 5)
    await go_online(setup)
    assert setup.knob.last("set_settings")["wifi_off_after_min"] == 60
    setup.knob.clear()
    await hass.services.async_call("number", "set_value", {"entity_id": "number.knob_one_wi_fi_off_after",
                                                           "value": 0}, blocking=True)  # 0: never
    assert setup.knob.kinds() == ["set_settings"]
    assert setup.knob.last("set_settings")["wifi_off_after_min"] == 0
    await hass.services.async_call("number", "set_value", {"entity_id": "number.knob_one_wi_fi_off_after",
                                                           "value": 90}, blocking=True)
    assert setup.entry.options["wifi_off_after_min"] == 90
    assert await hass.config_entries.async_reload(setup.entry.entry_id)
    await hass.async_block_till_done()
    await go_offline(setup)
    await go_online(setup)
    assert setup.knob.last("set_settings")["wifi_off_after_min"] == 90


async def test_wifi_off_is_quiet_and_wake_resends_everything(setup, caplog):
    """A knob whose Wi-Fi is off is unavailable in Home Assistant: no warning, one info line per
    disconnect, nothing pushed; on wake the connect sequence sends model, settings and values."""
    import logging
    hass = setup.hass
    await go_online(setup)
    await later(hass, 1)
    caplog.clear()
    caplog.set_level(logging.INFO)
    await go_offline(setup)
    setup.knob.clear()
    # Life goes on while it sleeps: states, settings, the radar.
    hass.states.async_set(SPEAKER, "playing", {"volume_level": 0.6, "media_title": "Song B"})
    await hass.services.async_call("number", "set_value", {"entity_id": "number.knob_one_dim_after",
                                                           "value": 30}, blocking=True)
    coordinator = setup.entry.runtime_data
    hass.states.async_set("binary_sensor.lounge_presence", "on")
    await coordinator.async_update_store({"radar": {"enabled": True, "entity_id": "binary_sensor.lounge_presence"}})
    hass.states.async_set("binary_sensor.lounge_presence", "off")
    await hass.async_block_till_done()
    await later(hass, 1)
    assert setup.knob.calls == []
    ours = [r for r in caplog.records if r.name.startswith("custom_components.domosenso_knob")]
    assert not [r for r in ours if r.levelno >= logging.WARNING]
    assert len([r for r in ours if r.levelno == logging.INFO and "disconnected" in r.getMessage()]) == 1
    await go_online(setup)
    assert setup.knob.kinds() == ["set_model", "set_settings", "set_values"]
    assert setup.knob.last("set_settings")["dim_after_s"] == 30


def test_strings_have_connecting():
    from custom_components.domosenso_knob.const import STRINGS
    assert (STRINGS["en"]["connecting"], STRINGS["de"]["connecting"], STRINGS["pl"]["connecting"]) == (
        "Connecting…", "Verbinde…", "Łączenie…")


async def test_two_wifi_off_cycles(setup, caplog):
    import logging
    hass = setup.hass
    await go_online(setup)
    await later(hass, 1)
    caplog.clear()
    caplog.set_level(logging.INFO)
    for _ in range(2):
        await go_offline(setup)
        setup.knob.clear()
        await go_online(setup)
        assert setup.knob.kinds() == ["set_model", "set_settings", "set_values"]
    ours = [r for r in caplog.records if r.name.startswith("custom_components.domosenso_knob")]
    assert not [r for r in ours if r.levelno >= logging.WARNING]
    assert len([r for r in ours if r.levelno == logging.INFO and "disconnected" in r.getMessage()]) == 2
