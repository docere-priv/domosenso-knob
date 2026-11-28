"""KnobStore: the per-room settings in the integration's own storage. Invented names only."""
import logging

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.domosenso_knob.store import AREA_DEFAULTS, DEFAULTS, KnobStore

from .knob_env import go_online, later, make_setup


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


async def test_store_defaults_and_deep_merge(hass, hass_storage):
    store = KnobStore(hass, "entry1")
    assert await store.async_load() == DEFAULTS
    data = await store.async_update({"areas": {"den": {"views": ["light", "media"], "scenes": ["scene.den_read"]}}})
    assert data["areas"]["den"] == {**AREA_DEFAULTS, "views": ["light", "media"], "scenes": ["scene.den_read"]}
    # Dicts merge, lists are replaced, null clears.
    data = await store.async_update({"areas": {"den": {"views": ["climate"], "scenes": None, "position": 2}},
                                     "radar": {"enabled": True}})
    assert data["areas"]["den"] == {**AREA_DEFAULTS, "views": ["climate"], "position": 2}
    assert data["radar"] == {"enabled": True, "entity_id": None}
    data = await store.async_update({"home_actions": [{"entity_id": "script.film", "label": "Film"}]})
    assert data["home_actions"] == [{"entity_id": "script.film", "label": "Film", "icon": None, "confirm": False}]
    await hass.async_block_till_done()
    # Saved under domosenso_knob.<entry_id>, version 1, and read back by a new store.
    assert hass_storage["domosenso_knob.entry1"]["version"] == 1
    assert await KnobStore(hass, "entry1").async_load() == data
    # A null area is back to its defaults.
    assert "den" not in (await store.async_update({"areas": {"den": None}}))["areas"]


@pytest.mark.parametrize("patch", [
    {"radar": {"enabled": "yes"}},
    {"areas": {"den": {"views": ["tv"]}}},
    {"areas": {"den": {"position": "first"}}},
    {"home_actions": [{"label": "no entity"}]},
    {"areas": {"den": {"media_player": "light.den"}}},
    {"unknown": 1},
])
async def test_store_refuses_invalid_patch(hass, patch):
    store = KnobStore(hass, "entry1")
    await store.async_load()
    with pytest.raises(ValueError):
        await store.async_update(patch)
    assert store.data == DEFAULTS


async def test_settings_gone_entities_fall_back(hass, caplog):
    """An overridden player or a favourite scene that Home Assistant no longer has falls back to the
    default, and each is logged once."""
    ctx = await make_setup(hass)
    coordinator = ctx.entry.runtime_data
    area = ctx.lounge.id
    hass.states.async_set("media_player.den_tv", "idle", {"friendly_name": "Den TV"})
    hass.states.async_set("scene.lounge_evening", "unknown", {"friendly_name": "Evening"})
    await coordinator.async_update_store({"areas": {area: {
        "media_player": "media_player.den_tv", "scenes": ["scene.lounge_evening"]}}})
    assert coordinator.store_view["areas"][area]["media_player"] == "media_player.den_tv"
    assert coordinator.store_view["areas"][area]["scenes"] == ["scene.lounge_evening"]
    await go_online(ctx)
    caplog.clear()
    caplog.set_level(logging.WARNING)
    hass.states.async_remove("media_player.den_tv")
    hass.states.async_remove("scene.lounge_evening")
    for i in range(3):  # three rebuilds, one warning each
        er.async_get(hass).async_update_entity("light.lounge", name=f"Lounge {i}")
        await hass.async_block_till_done()
        await later(hass, 0.3)
    view = coordinator.store_view["areas"][area]
    assert view["media_player"] is None and view["scenes"] is None
    # The store keeps the owner's choice: the entity may come back.
    assert coordinator.store_data["areas"][area]["media_player"] == "media_player.den_tv"
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert sum("media_player.den_tv" in w for w in warnings) == 1
    assert sum("scene.lounge_evening" in w for w in warnings) == 1


async def test_store_empty_scenes_is_the_default_and_scene_domains(hass, hass_storage):
    """Unticking the last favourite (an empty list) is all scenes (None), not none; a favourite may
    be what the area's scene list may hold and the knob can start (a script, a button)."""
    store = KnobStore(hass, "entry1")
    await store.async_load()
    data = await store.async_update({"areas": {"den": {"scenes": []}}})
    assert data["areas"]["den"]["scenes"] is None
    data = await store.async_update({"areas": {"den": {"scenes": ["script.den_film", "scene.den_read",
                                                                  "input_button.den_bell"]}}})
    assert data["areas"]["den"]["scenes"] == ["script.den_film", "scene.den_read", "input_button.den_bell"]
    with pytest.raises(ValueError):
        await store.async_update({"areas": {"den": {"scenes": ["light.den"]}}})
    # A stored empty list (an older card) is read back as the default.
    hass_storage["domosenso_knob.entry2"] = {"version": 1, "key": "domosenso_knob.entry2",
                                             "data": {"areas": {"den": {"scenes": []}}}}
    assert (await KnobStore(hass, "entry2").async_load())["areas"]["den"]["scenes"] is None


async def test_gone_quick_action_and_radar_are_warned_once(hass, caplog):
    ctx = await make_setup(hass)
    coordinator = ctx.entry.runtime_data
    area = ctx.lounge.id
    hass.states.async_set("script.lounge_film", "off", {"friendly_name": "Film"})
    hass.states.async_set("script.night", "off", {"friendly_name": "Night"})
    hass.states.async_set("binary_sensor.hall_presence", "off", {"device_class": "presence"})
    await coordinator.async_update_store({
        "home_actions": [{"entity_id": "script.night"}],
        "areas": {area: {"actions": [{"entity_id": "script.lounge_film"}]}},
        "radar": {"enabled": True, "entity_id": "binary_sensor.hall_presence"}})
    await go_online(ctx)
    caplog.clear()
    caplog.set_level(logging.WARNING)
    for entity in ("script.lounge_film", "script.night", "binary_sensor.hall_presence"):
        hass.states.async_remove(entity)
    for i in range(3):  # three rebuilds, one warning each
        er.async_get(hass).async_update_entity("light.lounge", name=f"Lounge {i}")
        await hass.async_block_till_done()
        await later(hass, 0.3)
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    for entity in ("script.lounge_film", "script.night", "binary_sensor.hall_presence"):
        assert sum(entity in w for w in warnings) == 1, entity
    # No dead button: the model leaves the gone actions out.
    assert all(not a for a in coordinator.model["actions"].values())
