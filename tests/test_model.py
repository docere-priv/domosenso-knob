import json
from dataclasses import replace

import pytest

from custom_components.domosenso_knob.const import MAX_CAROUSEL, MAX_LABEL, MAX_SCENES
from custom_components.domosenso_knob.model import (
    EntityState, KnobSettings, QuickAction, build_model, snapshot_from_dict)

SETTINGS = KnobSettings()


def carousel(model):
    return {c["id"]: c for c in model["carousel"]}


def test_model_living_room_media_and_light(home):
    model = build_model(home, SETTINGS, "en")
    assert carousel(model)["living_room"]["views"] == ["media", "light"]
    assert model["media"]["living_room"] == {
        "entity": "media_player.living_room_speaker", "sources": ["Streaming", "TV"]}
    assert model["light"]["living_room"]["entity"] == "light.living_room"
    assert model["light"]["living_room"]["scenes"] == [
        {"id": "scene.living_room_relax", "label": "Evening"},
        {"id": "scene.living_room_bright", "label": "Bright"}]
    assert carousel(model)["_home"]["label"] == "Apartment"
    json.dumps(model)  # the model is sent as JSON


def test_model_leaves_out_areas_with_neither_media_nor_light(home):
    ids = [c["id"] for c in build_model(home, SETTINGS, "en")["carousel"]]
    assert "hall" not in ids
    assert carousel(build_model(home, SETTINGS, "en"))["bedroom"]["views"] == ["media"]
    assert carousel(build_model(home, SETTINGS, "en"))["office"]["views"] == ["light"]


def test_model_order_from_rooms_input(home):
    ids = [c["id"] for c in build_model(home, SETTINGS, "en")["carousel"]]
    # rooms: living_room, bedroom, office, hall; then HA's remaining areas (kitchen)
    assert ids == ["_home", "living_room", "bedroom", "office", "kitchen"]
    reordered = replace(home, rooms=tuple(reversed(home.rooms)))
    ids = [c["id"] for c in build_model(reordered, SETTINGS, "en")["carousel"]]
    assert ids == ["_home", "office", "bedroom", "living_room", "kitchen"]


def test_model_without_pocket_store(home):
    model = build_model(replace(home, store=None), SETTINGS, "en")
    assert carousel(model)["living_room"]["views"] == ["media", "light"]


def test_model_store_not_assigned_area_is_hidden(home):
    store = {"areas": {"office": {"type": "none"}}, "picked": {}, "auto": {}}
    ids = [c["id"] for c in build_model(replace(home, store=store), SETTINGS, "en")["carousel"]]
    assert "office" not in ids


def test_model_labels_follow_language(home):
    model = build_model(home, SETTINGS, "de")
    assert model["lang"] == "de" and model["strings"]["apartment"] == "Wohnung"
    assert carousel(model)["_home"]["label"] == "Wohnung"
    # HA's area name wins, as in Pocket (homeModel: haArea.name || given.name || id)
    assert carousel(model)["living_room"]["label"] == "Living room"
    # without HA areas the inputs' room name stands in, in the language asked for
    no_areas = replace(home, areas=())
    assert carousel(build_model(no_areas, SETTINGS, "de"))["living_room"]["label"] == "Wohnzimmer"
    assert carousel(build_model(no_areas, SETTINGS, "pl"))["living_room"]["label"] == "Living room"


def test_model_hue_room_group_beats_first_light(home):
    assert build_model(home, SETTINGS, "en")["light"]["kitchen"]["entity"] == "light.kitchen_group"


def test_model_drops_missing_action_entity(home):
    actions = (QuickAction("script.tv", "TV", "mdi:television", False, None),
               QuickAction("script.gone", "Gone", None, False, None),
               QuickAction("light.office", "Office", None, True, "office"))
    raw_states = dict(home.states)
    from custom_components.domosenso_knob.model import EntityState
    raw_states["script.tv"] = EntityState("off", {})
    snap = replace(home, states=raw_states)
    model = build_model(snap, replace(SETTINGS, actions=actions), "en")
    assert model["actions"]["_home"] == [
        {"id": "script.tv", "label": "TV", "icon": "mdi:television", "confirm": False}]
    assert model["actions"]["office"] == [
        {"id": "light.office", "label": "Office", "icon": None, "confirm": True}]
    assert model["actions"]["living_room"] == []


def test_model_applies_limits(raw_home, caplog):
    raw_home["areas"] = [{"id": f"a{i}", "name": "N" * 60 if i == 0 else f"Area {i}"} for i in range(17)]
    raw_home["entities_by_area"] = {f"a{i}": [f"light.l{i}"] for i in range(17)}
    raw_home["states"] = {f"light.l{i}": {"state": "off", "attributes": {}} for i in range(17)}
    raw_home["rooms"] = []
    actions = tuple(QuickAction(f"light.l{i}", "L" * 70, None, False, None) for i in range(17))
    with caplog.at_level("WARNING"):
        model = build_model(snapshot_from_dict(raw_home), replace(SETTINGS, actions=actions), "en")
    assert len(model["carousel"]) == MAX_CAROUSEL
    assert all(len(c["label"]) <= MAX_LABEL for c in model["carousel"])
    assert len(carousel(model)["a0"]["label"]) == MAX_LABEL
    assert len(model["actions"]["_home"]) == 12
    assert len(model["actions"]["_home"][0]["label"]) == MAX_LABEL
    assert "limit" in caplog.text.lower()


def test_model_limits_scenes_and_sources(raw_home):
    raw_home["states"]["media_player.living_room_speaker"]["attributes"]["source_list"] = [f"S{i}" for i in range(12)]
    raw_home["rooms"][0]["scenes"] = [f"scene.s{i}" for i in range(30)]
    for i in range(30):
        raw_home["states"][f"scene.s{i}"] = {"state": "unknown", "attributes": {"friendly_name": f"Scene {i}"}}
    model = build_model(snapshot_from_dict(raw_home), SETTINGS, "en")
    assert len(model["media"]["living_room"]["sources"]) == 8
    assert len(model["light"]["living_room"]["scenes"]) == MAX_SCENES == 24


def test_model_drops_deleted_light_and_player(home):
    states = {k: v for k, v in home.states.items() if k not in ("light.office", "media_player.living_room_speaker")}
    model = build_model(replace(home, states=states), SETTINGS, "en")
    assert "office" not in carousel(model)
    assert carousel(model)["living_room"]["views"] == ["light"]


def test_model_version(home):
    assert build_model(home, SETTINGS, "en")["v"] == 1


def test_model_keeps_automation_action(home):
    states = {**home.states, "automation.evening_mode": EntityState("on")}
    settings = KnobSettings(actions=(QuickAction("automation.evening_mode", "Evening"),))
    model = build_model(replace(home, states=states), settings, "en")
    assert model["actions"]["_home"] == [
        {"id": "automation.evening_mode", "label": "Evening", "icon": None, "confirm": False}]


def _many_scenes(raw_home, count):
    raw_home["rooms"][0]["scenes"] = [f"scene.s{i}" for i in range(count)]
    for i in range(count):
        raw_home["states"][f"scene.s{i}"] = {"state": "unknown", "attributes": {"friendly_name": f"Scene {i}"}}
    return snapshot_from_dict(raw_home)


def _cut_notes(caplog):
    return [r.getMessage() for r in caplog.records if "firmware limit" in r.getMessage()]


def test_model_logs_each_cut_once_until_it_changes(raw_home, caplog):
    logged: set[str] = set()
    with caplog.at_level("WARNING"):
        for _ in range(3):  # rebuilds within seconds
            build_model(_many_scenes(raw_home, 30), SETTINGS, "en", logged_cuts=logged)
        assert len(_cut_notes(caplog)) == 1
        assert "30 cut to 24" in _cut_notes(caplog)[0]
        build_model(_many_scenes(raw_home, 31), SETTINGS, "en", logged_cuts=logged)
        assert len(_cut_notes(caplog)) == 2  # the cut changed
        build_model(_many_scenes(raw_home, 5), SETTINGS, "en", logged_cuts=logged)
        build_model(_many_scenes(raw_home, 31), SETTINGS, "en", logged_cuts=logged)
        assert len(_cut_notes(caplog)) == 3  # gone, then back: logged again


def test_model_without_memory_logs_every_build(raw_home, caplog):
    with caplog.at_level("WARNING"):
        build_model(_many_scenes(raw_home, 30), SETTINGS, "en")
        build_model(_many_scenes(raw_home, 30), SETTINGS, "en")
    assert len(_cut_notes(caplog)) == 2


def test_model_room_lights_as_entity_objects(home):
    # The home inputs may list lights as [{entity, name?}] (Pocket's page-kit.js reads both).
    rooms = tuple({**r, "lights": [{"entity": "light.office", "name": "Desk"}]} if r["id"] == "office" else r
                  for r in home.rooms)
    model = build_model(replace(home, rooms=rooms), SETTINGS, "en")
    assert model["light"]["office"]["entity"] == "light.office"


def test_model_keeps_21_scenes(raw_home):
    # A living room with 21 scenes keeps them all (the owner's last one was cut at 8).
    model = build_model(_many_scenes(raw_home, 21), SETTINGS, "en")
    assert len(model["light"]["living_room"]["scenes"]) == 21


def test_settings_defaults():
    assert (SETTINGS.volume_step, SETTINGS.brightness_step, SETTINGS.active_level) == (1, 5, 40)
