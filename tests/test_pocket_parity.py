"""Cases copied from Pocket's own tests (catalog components/pocket/cards): the same input must
give the same choice here.

Sources: lib/home-model.test.mjs ("lights and scenes: ...", the areas' order,
"a room of the inputs with no HA area is not an area ...") and pages/media-page.test.mjs
("players HA places in an area are offered after the home's own ...").
"""
from custom_components.domosenso_knob.model import (
    chosen_light, chosen_player, ordered_area_ids, snapshot_from_dict)


def snap(**kw):
    base = {"areas": [], "entities_by_area": {}, "states": {}, "rooms": [], "store": None}
    base.update(kw)
    return snapshot_from_dict(base)


LIGHT_HOME = dict(
    areas=[{"id": "living_room", "name": "Living room"}, {"id": "hall", "name": "Hall"}],
    entities_by_area={"living_room": ["light.lr", "light.lr_a", "light.lr_b", "scene.evening"]},
    states={"light.lr": {"state": "on", "attributes": {"entity_id": ["light.lr_a", "light.lr_b"]}},
            "light.lr_a": {"state": "on", "attributes": {}}, "light.lr_b": {"state": "off", "attributes": {}},
            "scene.evening": {"state": "scening", "attributes": {}}})


def test_light_group_stands_for_its_members():
    # home-model.test.mjs: found.lights == ["light.lr"], the hidden one left out (hidden entities
    # never reach the Snapshot: the adapter filters them like Pocket's `shown`)
    assert chosen_light(snap(**LIGHT_HOME), "living_room") == "light.lr"


def test_light_inputs_win():
    # home-model.test.mjs: rooms [{id: living_room, lights: "light.lr_a"}] -> "light.lr_a"
    s = snap(**LIGHT_HOME, rooms=[{"id": "living_room", "lights": "light.lr_a"}])
    assert chosen_light(s, "living_room") == "light.lr_a"


def test_no_lights_in_area():
    assert chosen_light(snap(**LIGHT_HOME), "hall") is None


def test_order_a_room_without_ha_area_is_not_an_area():
    # home-model.test.mjs: {rooms: [{id: cellar}]} with HA's areas -> no cellar
    s = snap(**LIGHT_HOME, rooms=[{"id": "cellar", "name": "Cellar"}])
    assert "cellar" not in ordered_area_ids(s)


def test_order_without_ha_areas_the_inputs_rooms_stand_in():
    # home-model.test.mjs: homeModel({states: {}}, {rooms: [cellar]}) -> [cellar]
    s = snap(rooms=[{"id": "cellar", "name": "Cellar"}])
    assert ordered_area_ids(s) == ["cellar"]


def test_room_area_key_maps_to_ha_area():
    # defaultsByArea: a room's `area`, else its id
    s = snap(**LIGHT_HOME, rooms=[{"id": "lounge", "area": "living_room"}])
    assert ordered_area_ids(s) == ["living_room", "hall"]


SPEAKER, BEDROOM, SONOS = ("media_player.living_room_speaker", "media_player.bedroom_speaker",
                           "media_player.office_speaker")
MEDIA_HOME = dict(
    areas=[{"id": "living_room", "name": "Living room"}, {"id": "bedroom", "name": "Bedroom"},
           {"id": "office", "name": "Office"}, {"id": "garage", "name": "Garage"}],
    rooms=[{"id": "living_room", "media": SPEAKER}, {"id": "bedroom", "media": BEDROOM}, {"id": "office"}],
    entities_by_area={"living_room": [SPEAKER], "office": [SONOS, "media_player.old_box"],
                      "garage": ["media_player.elsewhere"]},
    states={SPEAKER: {"state": "playing", "attributes": {}}, BEDROOM: {"state": "idle", "attributes": {}},
            SONOS: {"state": "idle", "attributes": {}},
            "media_player.old_box": {"state": "unavailable", "attributes": {}},
            "media_player.elsewhere": {"state": "idle", "attributes": {}}})


def test_players_named_first_then_found_unavailable_left_out():
    # media-page.test.mjs: [SPEAKER, BEDROOM, SONOS]; the office's is found by its area,
    # the unavailable old box is left out
    s = snap(**MEDIA_HOME)
    assert chosen_player(s, "living_room") == SPEAKER
    assert chosen_player(s, "bedroom") == BEDROOM
    assert chosen_player(s, "office") == SONOS


def test_found_players_in_an_area_without_a_room():
    assert chosen_player(snap(**MEDIA_HOME), "garage") == "media_player.elsewhere"


def test_named_unavailable_player_stays():
    # media.js playersOf: "a named one always stays"
    home = dict(MEDIA_HOME)
    home["states"] = {**MEDIA_HOME["states"], SPEAKER: {"state": "unavailable", "attributes": {}}}
    assert chosen_player(snap(**home), "living_room") == SPEAKER


def test_player_named_by_one_room_is_not_found_in_another():
    # playersOf: once each; the first room that names it keeps it
    home = dict(MEDIA_HOME)
    home["rooms"] = [{"id": "living_room", "media": SPEAKER}, {"id": "office", "media": SPEAKER}]
    s = snap(**home)
    assert chosen_player(s, "living_room") == SPEAKER
    assert chosen_player(s, "office") == SONOS
