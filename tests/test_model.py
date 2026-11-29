import json
from dataclasses import replace

from custom_components.domosenso_knob.const import MAX_HOME, MAX_LABEL, MAX_MODEL_BYTES, MAX_SCENES, MODEL_WARN_BYTES
from custom_components.domosenso_knob.dispatch import event_to_calls
from custom_components.domosenso_knob.model import (
    EntityState, KnobSettings, QuickAction, build_model, model_bytes, snapshot_from_dict)

SETTINGS = KnobSettings()


def home_ids(model):
    return [e["id"] for e in model["home"]]


def labels(model):
    return {e["id"]: e["label"] for e in model["home"]}


def test_model_living_room_media_and_light(home):
    model = build_model(home, SETTINGS, "en", room="living_room")
    assert model["apps"] == ["media", "light", "home"]
    assert model["media"] == {"entity": "media_player.living_room_speaker", "sources": ["Streaming", "TV"]}
    assert model["light"]["targets"][0]["entity"] == "light.living_room"
    assert model["light"]["targets"][0]["scenes"] == [
        {"id": "scene.living_room_relax", "label": "Evening"},
        {"id": "scene.living_room_bright", "label": "Bright"}]
    assert labels(model)["_home"] == "Apartment"
    json.dumps(model)  # the model is sent as JSON


def test_home_leaves_out_areas_with_nothing_to_summarise(home):
    ids = home_ids(build_model(home, SETTINGS, "en", room="living_room"))
    assert "hall" not in ids
    bedroom = build_model(home, SETTINGS, "en", room="bedroom")
    assert bedroom["apps"] == ["media", "home"]
    assert build_model(home, SETTINGS, "en", room="office")["apps"] == ["light", "home"]
    # The knob's room has nothing: Home only, the room still named.
    hall = build_model(home, SETTINGS, "en", room="hall")
    assert hall["apps"] == ["home"] and hall["room"] == {"id": "hall", "label": "Hall", "climate": False}


def test_home_order_from_rooms_input(home):
    # rooms: living_room, bedroom, office, hall; then HA's remaining areas (kitchen)
    assert home_ids(build_model(home, SETTINGS, "en", room=None)) == [
        "_home", "living_room", "bedroom", "office", "kitchen"]
    reordered = replace(home, rooms=tuple(reversed(home.rooms)))
    assert home_ids(build_model(reordered, SETTINGS, "en", room=None)) == [
        "_home", "office", "bedroom", "living_room", "kitchen"]


def test_model_without_pocket_store(home):
    model = build_model(replace(home, store=None), SETTINGS, "en", room="living_room")
    assert model["apps"] == ["media", "light", "home"]


def test_model_store_not_assigned_area_is_hidden(home):
    store = {"areas": {"office": {"type": "none"}}, "picked": {}, "auto": {}}
    assert "office" not in home_ids(build_model(replace(home, store=store), SETTINGS, "en", room="living_room"))


def test_model_labels_follow_language(home):
    model = build_model(home, SETTINGS, "de", room="living_room")
    assert model["lang"] == "de" and model["strings"]["apartment"] == "Wohnung"
    assert labels(model)["_home"] == "Wohnung"
    # HA's area name wins, as in Pocket (homeModel: haArea.name || given.name || id)
    assert model["room"]["label"] == "Living room"
    # without HA areas the inputs' room name stands in, in the language asked for
    no_areas = replace(home, areas=())
    assert build_model(no_areas, SETTINGS, "de", room="living_room")["room"]["label"] == "Wohnzimmer"
    assert build_model(no_areas, SETTINGS, "pl", room="living_room")["room"]["label"] == "Living room"
    assert labels(build_model(no_areas, SETTINGS, "de", room=None))["living_room"] == "Wohnzimmer"


def test_model_hue_room_group_beats_first_light(home):
    assert build_model(home, SETTINGS, "en", room="kitchen")["light"]["targets"][0]["entity"] == "light.kitchen_group"


def test_model_drops_missing_action_entity(home):
    actions = (QuickAction("script.tv", "TV", "mdi:television", False, None),
               QuickAction("script.gone", "Gone", None, False, None),
               QuickAction("light.office", "Office", None, True, "office"))
    snap = replace(home, states={**home.states, "script.tv": EntityState("off", {})})
    model = build_model(snap, replace(SETTINGS, actions=actions), "en", room="office")
    assert model["shortcuts"] == [
        {"id": "light.office", "label": "Office", "icon": None, "confirm": True},
        {"id": "script.tv", "label": "TV", "icon": "mdi:television", "confirm": False}]
    # Another room's quick actions are not this knob's.
    living = build_model(snap, replace(SETTINGS, actions=actions), "en", room="living_room")
    assert [s["id"] for s in living["shortcuts"]] == ["script.tv"]


def test_model_applies_limits(raw_home, caplog):
    raw_home["areas"] = [{"id": f"a{i}", "name": "N" * 60 if i == 0 else f"Area {i}"} for i in range(18)]
    raw_home["entities_by_area"] = {f"a{i}": [f"light.l{i}"] for i in range(18)}
    raw_home["states"] = {f"light.l{i}": {"state": "off", "attributes": {}} for i in range(18)}
    raw_home["rooms"] = []
    actions = tuple(QuickAction(f"light.l{i}", "L" * 70, None, False, None) for i in range(17))
    with caplog.at_level("WARNING"):
        model = build_model(snapshot_from_dict(raw_home), replace(SETTINGS, actions=actions), "en", room="a0")
    assert len(model["home"]) == MAX_HOME == 16
    assert all(len(e["label"]) <= MAX_LABEL for e in model["home"])
    assert len(model["room"]["label"]) == MAX_LABEL
    assert len(model["shortcuts"]) == 12
    assert len(model["shortcuts"][0]["label"]) == MAX_LABEL
    assert "limit" in caplog.text.lower()


def test_model_limits_scenes_and_sources(raw_home):
    raw_home["states"]["media_player.living_room_speaker"]["attributes"]["source_list"] = [f"S{i}" for i in range(12)]
    raw_home["rooms"][0]["scenes"] = [f"scene.s{i}" for i in range(30)]
    for i in range(30):
        raw_home["states"][f"scene.s{i}"] = {"state": "unknown", "attributes": {"friendly_name": f"Scene {i}"}}
    model = build_model(snapshot_from_dict(raw_home), SETTINGS, "en", room="living_room")
    assert len(model["media"]["sources"]) == 8
    assert len(model["light"]["targets"][0]["scenes"]) == MAX_SCENES == 24


def test_model_drops_deleted_light_and_player(home):
    states = {k: v for k, v in home.states.items() if k not in ("light.office", "media_player.living_room_speaker")}
    snap = replace(home, states=states)
    assert "office" not in home_ids(build_model(snap, SETTINGS, "en", room="living_room"))
    model = build_model(snap, SETTINGS, "en", room="living_room")
    assert model["apps"] == ["light", "home"] and "media" not in model


def test_model_version(home):
    assert build_model(home, SETTINGS, "en", room="living_room")["v"] == 2


def test_model_keeps_automation_action(home):
    states = {**home.states, "automation.evening_mode": EntityState("on")}
    settings = KnobSettings(actions=(QuickAction("automation.evening_mode", "Evening"),))
    model = build_model(replace(home, states=states), settings, "en", room="living_room")
    assert model["shortcuts"] == [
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
            build_model(_many_scenes(raw_home, 30), SETTINGS, "en", room="living_room", logged_cuts=logged)
        assert len(_cut_notes(caplog)) == 1
        assert "30 cut to 24" in _cut_notes(caplog)[0]
        build_model(_many_scenes(raw_home, 31), SETTINGS, "en", room="living_room", logged_cuts=logged)
        assert len(_cut_notes(caplog)) == 2  # the cut changed
        build_model(_many_scenes(raw_home, 5), SETTINGS, "en", room="living_room", logged_cuts=logged)
        build_model(_many_scenes(raw_home, 31), SETTINGS, "en", room="living_room", logged_cuts=logged)
        assert len(_cut_notes(caplog)) == 3  # gone, then back: logged again


def test_model_without_memory_logs_every_build(raw_home, caplog):
    with caplog.at_level("WARNING"):
        build_model(_many_scenes(raw_home, 30), SETTINGS, "en", room="living_room")
        build_model(_many_scenes(raw_home, 30), SETTINGS, "en", room="living_room")
    assert len(_cut_notes(caplog)) == 2


def test_model_room_lights_as_entity_objects(home):
    # The home inputs may list lights as [{entity, name?}] (Pocket's page-kit.js reads both).
    rooms = tuple({**r, "lights": [{"entity": "light.office", "name": "Desk"}]} if r["id"] == "office" else r
                  for r in home.rooms)
    assert build_model(replace(home, rooms=rooms), SETTINGS, "en", room="office")["light"]["targets"][0]["entity"] == "light.office"


def test_model_keeps_21_scenes(raw_home):
    # A living room with 21 scenes keeps them all (the owner's last one was cut at 8).
    model = build_model(_many_scenes(raw_home, 21), SETTINGS, "en", room="living_room")
    assert len(model["light"]["targets"][0]["scenes"]) == 21


def test_settings_defaults():
    assert (SETTINGS.volume_step, SETTINGS.brightness_step, SETTINGS.active_level) == (1, 5, 40)


# --- whole source names (dispatch matches them exactly) ------------------------------------------

def test_model_keeps_long_source_names_whole(raw_home):
    long_name = "Network streaming input with a very long vendor name, 61 chars"
    raw_home["states"]["media_player.living_room_speaker"]["attributes"]["source_list"] = [long_name, "TV"]
    model = build_model(snapshot_from_dict(raw_home), SETTINGS, "en", room="living_room")
    assert model["media"]["sources"] == [long_name, "TV"]
    calls = event_to_calls({"area": "living_room", "view": "media", "kind": "action",
                            "target": f"source:{long_name}"}, model, SETTINGS)
    assert calls == [("media_player", "select_source",
                      {"entity_id": "media_player.living_room_speaker", "source": long_name})]


# --- the model's size (the knob refuses more than MAX_MODEL_BYTES) -------------------------------

def _big_room(raw_home, scenes, scene_id_len=40, sources=0, source_len=300):
    """A room with a light and `scenes` scenes of long ids and names, and a player with `sources`
    sources of `source_len` characters (source names travel whole)."""
    raw_home["areas"] = [{"id": "den", "name": "Den"}]
    raw_home["rooms"] = []
    raw_home["states"] = {"light.den": {"state": "on", "attributes": {}}}
    ids = ["light.den"]
    for j in range(scenes):
        sid = f"scene.{j:02d}" + "x" * scene_id_len
        ids.append(sid)
        raw_home["states"][sid] = {"state": "unknown", "attributes": {"friendly_name": f"{j:02d}" + "ż" * 46}}
    if sources:
        ids.append("media_player.den")
        raw_home["states"]["media_player.den"] = {"state": "idle", "attributes": {
            "supported_features": 2048, "source_list": [f"{k:02d}" + "S" * source_len for k in range(sources)]}}
    raw_home["entities_by_area"] = {"den": ids}
    return snapshot_from_dict(raw_home)


def test_model_size_is_the_sent_text_in_utf8():
    model = {"label": "żż"}
    assert model_bytes(model) == len('{"label":"żż"}'.encode())  # not "\\u017c" escapes


def test_model_under_the_limit_is_not_cut(raw_home, caplog):
    with caplog.at_level("WARNING"):
        model = build_model(_big_room(raw_home, 5), SETTINGS, "en", room="den")
    assert len(model["light"]["targets"][0]["scenes"]) == 5
    assert _cut_notes(caplog) == []


def test_model_above_the_limit_cuts_scenes_until_it_fits(raw_home, caplog):
    snap = _big_room(raw_home, 24, scene_id_len=1500)
    logged: set[str] = set()
    with caplog.at_level("WARNING"):
        model = build_model(snap, SETTINGS, "pl", room="den", logged_cuts=logged)
        size = model_bytes(model)
        assert size <= MAX_MODEL_BYTES
        assert 0 < len(model["light"]["targets"][0]["scenes"]) < 24
        notes = _cut_notes(caplog)
        assert any(f"to fit the model in {MAX_MODEL_BYTES} bytes" in n for n in notes)
        assert size <= MODEL_WARN_BYTES or any("near the knob's limit" in n for n in notes)
        build_model(snap, SETTINGS, "pl", room="den", logged_cuts=logged)
        assert _cut_notes(caplog) == notes  # warned once


def test_model_cuts_sources_when_scenes_are_not_enough(raw_home, caplog):
    with caplog.at_level("WARNING"):
        model = build_model(_big_room(raw_home, 2, sources=8, source_len=4500), SETTINGS, "en", room="den")
    assert model_bytes(model) <= MAX_MODEL_BYTES
    assert model["light"]["targets"][0]["scenes"] == []
    assert len(model["media"]["sources"]) < 8
    assert any("sources of media_player.den" in n for n in _cut_notes(caplog))


def test_model_near_the_limit_warns(raw_home, caplog):
    snap = _big_room(raw_home, 24, scene_id_len=1000)
    with caplog.at_level("WARNING"):
        model = build_model(snap, SETTINGS, "en", room="den")
    assert MODEL_WARN_BYTES < model_bytes(model) <= MAX_MODEL_BYTES
    assert len(model["light"]["targets"][0]["scenes"]) == 24
    assert any("near the knob's limit" in n for n in _cut_notes(caplog))
