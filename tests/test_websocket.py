"""The settings websocket API (domosenso_knob/settings, domosenso_knob/settings/update) and the
migration of the quick-actions text entity. Invented names only."""
import pytest
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er

from custom_components.domosenso_knob.const import DOMAIN
from custom_components.domosenso_knob.store import DEFAULTS

from .knob_env import LAMP, SPEAKER, go_offline, go_online, later, make_setup


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
async def setup(hass):
    return await make_setup(hass)


async def ws(client, **msg):
    await client.send_json_auto_id(msg)
    return await client.receive_json()


def place(hass, entity_id, area_id, **attrs):
    domain, object_id = entity_id.split(".", 1)
    entry = er.async_get(hass).async_get_or_create(domain, "demo", object_id, suggested_object_id=object_id)
    if area_id:
        er.async_get(hass).async_update_entity(entry.entity_id, area_id=area_id)
    hass.states.async_set(entry.entity_id, attrs.pop("state", "unknown"), attrs)


async def test_ws_settings_returns_choices(setup, hass_ws_client):
    hass = setup.hass
    study = ar.async_get(hass).async_create("Study")
    place(hass, "light.study_desk", study.id, state="off", friendly_name="Desk")
    place(hass, "scene.lounge_evening", setup.lounge.id, friendly_name="Evening")
    place(hass, "scene.lounge_bright", setup.lounge.id, friendly_name="Bright")
    place(hass, "sensor.study_temperature", study.id, state="21.5", device_class="temperature")
    place(hass, "media_player.hall_radio", None, state="off")  # a player with no area
    place(hass, "script.film_night", None, state="off")
    place(hass, "automation.goodnight", None, state="on")
    place(hass, "binary_sensor.lounge_presence", setup.lounge.id, state="off", device_class="presence")
    place(hass, "binary_sensor.front_door", None, state="off", device_class="door")
    client = await hass_ws_client(hass)
    msg = await ws(client, type="domosenso_knob/settings", entry_id=setup.entry.entry_id)
    assert msg["success"], msg
    result = msg["result"]
    assert result["settings"] == DEFAULTS
    areas = {a["id"]: a for a in result["areas"]}
    assert areas[setup.lounge.id] == {"id": setup.lounge.id, "name": "Lounge",
                                      "has": {"media": True, "light": True, "climate": False}}
    assert areas[study.id]["has"] == {"media": False, "light": True, "climate": True}
    assert result["players"] == ["media_player.hall_radio", SPEAKER]
    assert result["scenes"][setup.lounge.id] == [{"id": "scene.lounge_evening", "label": "Evening"},
                                                 {"id": "scene.lounge_bright", "label": "Bright"}]
    assert result["scenes"].get(study.id, []) == []
    assert result["actions_available"] == ["automation.goodnight", "scene.lounge_bright",
                                           "scene.lounge_evening", "script.film_night"]
    assert result["radar_candidates"] == ["binary_sensor.lounge_presence"]
    assert LAMP not in result["actions_available"]


def hue_group(hass, name, kind, light_id, scenes, area_id=None):
    """A Hue-like group: a device holding the group's light and its scenes (`(object id, smart?)`)."""
    from homeassistant.helpers import device_registry as dr
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    entry = MockConfigEntry(domain="hue_like")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id,
                                                    identifiers={("hue_like", light_id)}, name=name)
    ents = er.async_get(hass)
    light = ents.async_get_or_create("light", "hue_like", light_id, suggested_object_id=light_id,
                                     config_entry=entry, device_id=device.id)
    if area_id:
        ents.async_update_entity(light.entity_id, area_id=area_id)
    hass.states.async_set(light.entity_id, "off", {"friendly_name": name, "is_hue_group": True, "hue_type": kind})
    out = []
    for object_id, is_smart in scenes:
        scene = ents.async_get_or_create("scene", "hue_like", object_id, suggested_object_id=object_id,
                                         config_entry=entry, device_id=device.id)
        attrs = {"friendly_name": object_id.replace("_", " "), "group_name": name, "group_type": kind,
                 "name": object_id}
        attrs.update({"is_active": False} if is_smart else {"speed": 0.5, "brightness": 128, "is_dynamic": False})
        hass.states.async_set(scene.entity_id, "unknown", attrs)
        out.append(scene.entity_id)
    return light.entity_id, out


async def test_ws_settings_offers_lights_and_scenes_by_light(setup, hass_ws_client):
    hass = setup.hass
    sofa, (film, daylight) = hue_group(hass, "Sofa nook", "zone", "sofa_nook",
                                       [("sofa_film", False), ("sofa_daylight", True)])
    place(hass, "scene.lounge_evening", setup.lounge.id, friendly_name="Evening")
    place(hass, "light.hall_strip", None, state="off", friendly_name="Strip")
    client = await hass_ws_client(hass)
    msg = await ws(client, type="domosenso_knob/settings", entry_id=setup.entry.entry_id)
    assert msg["success"], msg
    result = msg["result"]
    assert result["lights"] == ["light.hall_strip", LAMP, sofa]
    # The room's light offers the room's scenes; a zone its group's; a light without any is left out.
    assert result["scenes_by_light"] == {
        LAMP: [{"id": "scene.lounge_evening", "label": "Evening"}],
        sofa: [{"id": film, "label": "sofa film"}, {"id": daylight, "label": "sofa daylight"}]}
    assert result["on_scene_defaults"] == {sofa: daylight}


async def test_zones_reach_the_knob_and_a_tap_activates_the_smart_scene(setup, hass_ws_client):
    from homeassistant.core import ServiceCall
    hass = setup.hass
    sofa, (film, daylight) = hue_group(hass, "Sofa nook", "zone", "sofa_nook",
                                       [("sofa_film", False), ("sofa_daylight", True)])
    scene_calls: list[ServiceCall] = []
    hass.services.async_register("scene", "turn_on", lambda call: scene_calls.append(call))
    await go_online(setup)
    await later(hass, 1)
    client = await hass_ws_client(hass)
    msg = await ws(client, type="domosenso_knob/settings/update", entry_id=setup.entry.entry_id,
                   patch={"areas": {setup.lounge.id: {"zones": [sofa]}}})
    assert msg["success"], msg
    targets = setup.knob.last("set_model")["light"]["targets"]
    assert [t["entity"] for t in targets] == [LAMP, sofa]
    assert targets[1] == {"entity": sofa, "label": "Sofa nook", "on_scene": daylight,
                          "scenes": [{"id": film, "label": "sofa film"}, {"id": daylight, "label": "sofa daylight"}]}
    hass.bus.async_fire("esphome.knob_input", {"device_id": setup.device.id, "knob": "knob-one",
                                               "area": setup.lounge.id, "view": "light", "kind": "tap",
                                               "target": f"toggle:{sofa}", "value": "0"})
    await hass.async_block_till_done()
    assert [c.data["entity_id"] for c in scene_calls] == [daylight]


async def test_ws_unknown_entry_is_an_error(setup, hass_ws_client):
    client = await hass_ws_client(setup.hass)
    msg = await ws(client, type="domosenso_knob/settings", entry_id="nope")
    assert not msg["success"] and msg["error"]["code"] == "not_found"


async def test_ws_update_requires_admin(setup, hass_ws_client, hass_read_only_access_token):
    client = await hass_ws_client(setup.hass, hass_read_only_access_token)
    msg = await ws(client, type="domosenso_knob/settings/update", entry_id=setup.entry.entry_id,
                   patch={"radar": {"enabled": True}})
    assert not msg["success"] and msg["error"]["code"] == "unauthorized"
    msg = await ws(client, type="domosenso_knob/settings", entry_id=setup.entry.entry_id)
    assert not msg["success"] and msg["error"]["code"] == "unauthorized"
    assert setup.entry.runtime_data.store_data == DEFAULTS


async def test_ws_update_invalid_patch_is_an_error(setup, hass_ws_client):
    client = await hass_ws_client(setup.hass)
    msg = await ws(client, type="domosenso_knob/settings/update", entry_id=setup.entry.entry_id,
                   patch={"areas": {setup.lounge.id: {"views": ["tv"]}}})
    assert not msg["success"] and msg["error"]["code"] == "invalid_format"


async def test_ws_update_resends_settings_and_model(setup, hass_ws_client):
    hass = setup.hass
    hass.states.async_set("script.film_night", "off", {"friendly_name": "Film night"})
    await go_online(setup)
    await later(hass, 1)
    setup.knob.clear()
    client = await hass_ws_client(hass)
    actions = [{"entity_id": "script.film_night", "label": "Film", "icon": "mdi:movie"}]
    msg = await ws(client, type="domosenso_knob/settings/update", entry_id=setup.entry.entry_id,
                   patch={"home_actions": actions})
    assert msg["success"], msg
    assert msg["result"]["settings"]["home_actions"] == [{**actions[0], "confirm": False}]
    assert setup.knob.kinds()[:2] == ["set_model", "set_settings"]
    assert setup.knob.last("set_model")["shortcuts"] == [
        {"id": "script.film_night", "label": "Film", "icon": "mdi:movie", "confirm": False}]
    # A room's own action goes to that room's list.
    setup.knob.clear()
    msg = await ws(client, type="domosenso_knob/settings/update", entry_id=setup.entry.entry_id,
                   patch={"areas": {setup.lounge.id: {"actions": [{"entity_id": "script.film_night",
                                                                   "label": "Film here"}]}}})
    assert msg["success"], msg
    # The room's first, then the apartment's.
    assert [s["label"] for s in setup.knob.last("set_model")["shortcuts"]] == ["Film here", "Film"]
    # A change that leaves the model as it is: settings only.
    setup.knob.clear()
    msg = await ws(client, type="domosenso_knob/settings/update", entry_id=setup.entry.entry_id,
                   patch={"radar": {"entity_id": "binary_sensor.lounge_presence"}})
    assert msg["success"], msg
    assert setup.knob.kinds() == ["set_settings"]


async def test_settings_update_while_offline_resent_on_connect(setup, hass_ws_client):
    """The store is the truth: writes while the knob is away (the last one wins) reach it on connect."""
    hass = setup.hass
    hass.states.async_set("script.film_night", "off")
    hass.states.async_set("script.lights_out", "off")
    await go_online(setup)
    await go_offline(setup)
    setup.knob.clear()
    first, second = await hass_ws_client(hass), await hass_ws_client(hass)  # two browsers
    for client, entity in ((first, "script.film_night"), (second, "script.lights_out")):
        msg = await ws(client, type="domosenso_knob/settings/update", entry_id=setup.entry.entry_id,
                       patch={"home_actions": [{"entity_id": entity, "label": "Go"}]})
        assert msg["success"], msg
    assert setup.knob.calls == []
    await go_online(setup)
    assert setup.knob.kinds() == ["set_model", "set_settings", "set_values"]
    assert [a["id"] for a in setup.knob.last("set_model")["shortcuts"]] == ["script.lights_out"]


async def test_migrates_text_quick_actions_into_store(hass, hass_storage):
    def old_text_entity(hass, entry, device):
        er.async_get(hass).async_get_or_create("text", DOMAIN, f"{device.id}_quick_actions", config_entry=entry,
                                               device_id=device.id, suggested_object_id="knob_one_quick_actions")

    hass.states.async_set("automation.x", "on")
    ctx = await make_setup(hass, options={"actions": [{"entity_id": "automation.x", "label": "TV"}],
                                          "dim_after_s": 30}, before=old_text_entity)
    coordinator = ctx.entry.runtime_data
    assert coordinator.store_data["home_actions"] == [
        {"entity_id": "automation.x", "label": "TV", "icon": None, "confirm": False}]
    assert er.async_get(hass).async_get_entity_id("text", DOMAIN, f"{ctx.device.id}_quick_actions") is None
    assert "actions" not in ctx.entry.options and ctx.entry.options["dim_after_s"] == 30
    # Once: a reload does not add them again.
    assert await hass.config_entries.async_reload(ctx.entry.entry_id)
    await hass.async_block_till_done()
    assert len(ctx.entry.runtime_data.store_data["home_actions"]) == 1
    await go_online(ctx)
    assert ctx.knob.last("set_model")["shortcuts"][0]["id"] == "automation.x"


async def test_migration_drops_only_bad_actions(hass, caplog):
    hass.states.async_set("script.film_night", "off")
    old = [{"entity_id": "script.film_night", "label": "Film"}, {"label": "no entity"},
           {"entity_id": "light.lounge", "label": "Not an action"},
           {"entity_id": "script.reading", "label": "Read", "area": "lounge_area"}]
    ctx = await make_setup(hass, options={"actions": old})
    data = ctx.entry.runtime_data.store_data
    assert [a["entity_id"] for a in data["home_actions"]] == ["script.film_night"]
    assert [a["entity_id"] for a in data["areas"]["lounge_area"]["actions"]] == ["script.reading"]
    dropped = [r for r in caplog.records if r.levelname == "WARNING" and "dropped" in r.getMessage()]
    assert len(dropped) == 2
    assert "actions" not in ctx.entry.options


async def test_ws_settings_knob_area_and_icons(hass, hass_ws_client):
    # The knob's room: its device's area, by id and name.
    setup = await make_setup(hass)
    client = await hass_ws_client(hass)
    msg = await ws(client, type="domosenso_knob/settings", entry_id=setup.entry.entry_id)
    assert msg["success"], msg
    result = msg["result"]
    assert result["knob_area"] == {"id": setup.lounge.id, "name": "Lounge", "light": LAMP}
    # The icons the firmware draws (knob_icons.json, the catalog's icons.yaml): the generic one
    # first, then the launcher's apps.
    icons = result["icons"]
    assert icons[0] == "mdi:gesture-tap"
    assert {"mdi:music", "mdi:lightbulb", "mdi:home", "mdi:movie"} <= set(icons)
    assert all(name.startswith("mdi:") for name in icons)
    assert len(icons) == len(set(icons))


async def test_ws_settings_no_area(hass, hass_ws_client):
    setup = await make_setup(hass, in_lounge=False)
    client = await hass_ws_client(hass)
    msg = await ws(client, type="domosenso_knob/settings", entry_id=setup.entry.entry_id)
    assert msg["success"], msg
    assert msg["result"]["knob_area"] is None


async def test_icons_loaded_without_blocking(hass, hass_ws_client):
    # The icon list is read once in an executor job during setup, never at import and never on the
    # event loop (Home Assistant logs a blocking call otherwise).
    from custom_components.domosenso_knob import websocket

    assert not hasattr(websocket, "ICONS")
    hass.data.pop(DOMAIN, None)
    setup = await make_setup(hass)
    loaded = hass.data[DOMAIN]["icons"]
    assert loaded[0] == "mdi:gesture-tap" and "mdi:lightbulb" in loaded
    client = await hass_ws_client(hass)
    msg = await ws(client, type="domosenso_knob/settings", entry_id=setup.entry.entry_id)
    assert msg["result"]["icons"] == loaded


async def test_a_late_smart_scene_state_reaches_the_model(setup, hass_ws_client):
    """At a Hue start the scenes' states can come after the light's: a scene on a target's device
    is followed before it has a state, and its arrival rebuilds the model."""
    hass = setup.hass
    sofa, (daylight,) = hue_group(hass, "Sofa nook", "zone", "sofa_nook", [("sofa_daylight", True)])
    attrs = dict(hass.states.get(daylight).attributes)
    hass.states.async_remove(daylight)  # registered, no state yet
    await go_online(setup)
    await later(hass, 1)
    client = await hass_ws_client(hass)
    msg = await ws(client, type="domosenso_knob/settings/update", entry_id=setup.entry.entry_id,
                   patch={"areas": {setup.lounge.id: {"zones": [sofa]}}})
    assert msg["success"], msg
    assert setup.knob.last("set_model")["light"]["targets"][1]["on_scene"] is None
    hass.states.async_set(daylight, "unknown", attrs)
    await hass.async_block_till_done()
    await later(hass, 1)
    assert setup.knob.last("set_model")["light"]["targets"][1]["on_scene"] == daylight


async def test_ws_settings_knob_area_light(setup, hass_ws_client):
    """The room's own light, as the model's first target: chosen_light, hidden by the views setting."""
    hass = setup.hass
    client = await hass_ws_client(hass)
    msg = await ws(client, type="domosenso_knob/settings", entry_id=setup.entry.entry_id)
    assert msg["result"]["knob_area"]["light"] == LAMP
    msg = await ws(client, type="domosenso_knob/settings/update", entry_id=setup.entry.entry_id,
                   patch={"areas": {setup.lounge.id: {"views": ["media"]}}})
    assert msg["success"], msg
    msg = await ws(client, type="domosenso_knob/settings", entry_id=setup.entry.entry_id)
    assert msg["result"]["knob_area"]["light"] is None
