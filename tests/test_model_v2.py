"""Protocol v2: the model scoped to the knob's own room (its device's area). Invented names only."""
import copy
from dataclasses import replace

import pytest

from custom_components.domosenso_knob.const import PROTOCOL_VERSION
from custom_components.domosenso_knob.coordinator import (
    read_start_view,
    start_view_options,
)
from custom_components.domosenso_knob.dispatch import event_to_calls
from custom_components.domosenso_knob.model import (
    KnobSettings,
    QuickAction,
    build_model,
    snapshot_from_dict,
)
from custom_components.domosenso_knob.store import AREA_DEFAULTS, DEFAULTS
from custom_components.domosenso_knob.values import build_values

from .knob_env import go_online, later, make_setup


def st(state, **attrs):
    return {"state": str(state), "attributes": attrs}


def raw_home():
    """Living Room (speaker with sources, a light, a scene, a temperature sensor), Kitchen (a
    speaker, a light), Bedroom (nothing)."""
    return {
        "areas": [{"id": "living_room", "name": "Living Room"}, {"id": "kitchen", "name": "Kitchen"},
                  {"id": "bedroom", "name": "Bedroom"}],
        "entities_by_area": {
            "living_room": ["media_player.x", "light.x", "scene.x", "sensor.living_room_temperature"],
            "kitchen": ["media_player.kitchen", "light.kitchen"],
        },
        "states": {
            "media_player.x": st("idle", volume_level=0.2, supported_features=2048, source_list=["TV", "Radio"]),
            "media_player.kitchen": st("playing", volume_level=0.5, media_title="Song K"),
            "light.x": st("on", brightness=128),
            "light.kitchen": st("off"),
            "scene.x": st("unknown", friendly_name="Evening"),
            "sensor.living_room_temperature": st("21.5", device_class="temperature"),
            "script.tv_on": st("off"),
        },
        "rooms": [],
    }


def home(**changes):
    raw = raw_home()
    for key, value in changes.items():
        if key == "states":
            raw["states"].update(value)
        else:
            raw[key] = value
    return snapshot_from_dict(raw)


def with_settings(snapshot, areas):
    data = copy.deepcopy(DEFAULTS)
    for area_id, area in areas.items():
        data["areas"][area_id] = {**AREA_DEFAULTS, **area}
    return replace(snapshot, settings=data)


TV = QuickAction("script.tv_on", "TV", "mdi:television", False, "living_room")
SETTINGS = KnobSettings(actions=(TV,))


def test_protocol_version_is_2():
    assert PROTOCOL_VERSION == 2
    assert build_model(home(), SETTINGS, "en", room="living_room")["v"] == 2


def test_model_v2_room_scoped():
    model = build_model(home(), SETTINGS, "en", room="living_room")
    strings = model.pop("strings")
    assert model == {
        "v": 2, "lang": "en",
        "room": {"id": "living_room", "label": "Living Room", "climate": True},
        "apps": ["shortcuts", "media", "light", "home"],
        "media": {"entity": "media_player.x", "sources": ["TV", "Radio"]},
        "light": {"targets": [{"entity": "light.x", "label": "Living Room", "on_scene": None,
                               "scenes": [{"id": "scene.x", "label": "Evening"}]}]},
        "shortcuts": [{"id": "script.tv_on", "label": "TV", "icon": "mdi:television", "confirm": False}],
        "home": [{"id": "_home", "label": "Apartment"}, {"id": "kitchen", "label": "Kitchen"}],
    }
    assert (strings["app_shortcuts"], strings["app_media"], strings["app_light"], strings["app_room"],
            strings["app_home"]) == ("Shortcuts", "Media", "Light", "Room", "Home")
    assert strings["no_area"] == "Assign the knob to an area in Home Assistant"
    assert not [k for k in strings if k.startswith("menu_")]


@pytest.mark.parametrize(("lang", "expected"), [
    ("de", ("Kurzbefehle", "Medien", "Licht", "Raum", "Wohnung", "Den Knopf in Home Assistant einem Bereich zuweisen")),
    ("pl", ("Skróty", "Multimedia", "Światło", "Pokój", "Mieszkanie", "Przypisz knob do obszaru w Home Assistant")),
])
def test_app_strings_translated(lang, expected):
    strings = build_model(home(), SETTINGS, lang, room="living_room")["strings"]
    assert tuple(strings[k] for k in ("app_shortcuts", "app_media", "app_light", "app_room", "app_home",
                                      "no_area")) == expected


def test_model_without_area_home_only():
    model = build_model(home(), SETTINGS, "en", room=None)
    assert model["room"] is None
    assert model["apps"] == ["home"]
    assert not {"media", "light", "shortcuts"} & set(model)
    assert model["home"] == [{"id": "_home", "label": "Apartment"}, {"id": "living_room", "label": "Living Room"},
                             {"id": "kitchen", "label": "Kitchen"}]


def test_apps_omit_empty():
    # No player, no climate sensor in the living room, no shortcuts.
    snap = home(entities_by_area={"living_room": ["light.x"], "kitchen": ["media_player.kitchen"]})
    model = build_model(snap, KnobSettings(), "en", room="living_room")
    assert model["apps"] == ["light", "home"]
    assert "media" not in model and "shortcuts" not in model
    assert model["room"] == {"id": "living_room", "label": "Living Room", "climate": False}
    # The area's `views` setting still hides a part of the room.
    model = build_model(with_settings(home(), {"living_room": {"views": ["media", "climate"]}}), SETTINGS, "en",
                        room="living_room")
    assert model["apps"] == ["shortcuts", "media", "home"] and "light" not in model


def test_media_follows_room_player_only():
    # The kitchen plays, the living room is idle: Media stays on the living room's player.
    snap = home()
    model = build_model(snap, SETTINGS, "en", room="living_room")
    assert model["media"]["entity"] == "media_player.x"
    values = build_values(snap, model, "living_room", "launcher")
    assert values["media"]["state"] == "idle" and values["media"]["volume"] == 20
    assert build_values(snap, model, "living_room", "media")["media"]["state"] == "idle"
    # The area's own player setting picks it.
    snap = with_settings(home(), {"living_room": {"media_player": "media_player.kitchen"}})
    assert build_model(snap, SETTINGS, "en", room="living_room")["media"]["entity"] == "media_player.kitchen"


def test_dispatch_volume_targets_room_player():
    snap = home()
    model = build_model(snap, SETTINGS, "en", room="living_room")
    turn = {"area": "living_room", "view": "media", "kind": "turn", "target": "", "value": "40"}
    assert event_to_calls(turn, model, SETTINGS, states=snap.states) == [
        ("media_player", "volume_set", {"entity_id": "media_player.x", "volume_level": 0.4})]
    # The pseudo-area of v1 and other rooms call nothing.
    for area in ("_media", "kitchen", "_home"):
        assert event_to_calls({**turn, "area": area}, model, SETTINGS, states=snap.states) == []
    light = {"area": "living_room", "view": "light", "kind": "turn", "target": "light.x", "value": "0"}
    assert event_to_calls(light, model, SETTINGS, states=snap.states) == [
        ("light", "turn_off", {"entity_id": "light.x"})]
    run = {"area": "living_room", "view": "shortcuts", "kind": "action", "target": "script.tv_on", "value": "0"}
    assert event_to_calls(run, model, SETTINGS, states=snap.states) == [
        ("script", "turn_on", {"entity_id": "script.tv_on"})]
    assert event_to_calls({**run, "target": "scene.x"}, model, SETTINGS, states=snap.states) == [
        ("scene", "turn_on", {"entity_id": "scene.x"})]
    assert event_to_calls({**run, "target": "source:Radio"}, model, SETTINGS, states=snap.states) == [
        ("media_player", "select_source", {"entity_id": "media_player.x", "source": "Radio"})]


def _scripts(prefix, count, area):
    states = {f"script.{prefix}_{i}": st("off") for i in range(count)}
    actions = tuple(QuickAction(f"script.{prefix}_{i}", f"{prefix} {i}", None, False, area) for i in range(count))
    return states, actions


def test_shortcuts_room_then_home_capped():
    room_states, room_actions = _scripts("room", 14, "living_room")
    home_states, home_actions = _scripts("home", 3, None)
    kitchen_states, kitchen_actions = _scripts("kitchen", 2, "kitchen")
    snap = home(states={**room_states, **home_states, **kitchen_states})
    # The apartment's come first in the settings; the room's still lead.
    settings = KnobSettings(actions=home_actions + room_actions + kitchen_actions)
    shortcuts = build_model(snap, settings, "en", room="living_room")["shortcuts"]
    assert [s["id"] for s in shortcuts] == ([f"script.room_{i}" for i in range(12)]
                                            + [f"script.home_{i}" for i in range(3)])


def test_shortcuts_skip_gone_entities():
    settings = KnobSettings(actions=(QuickAction("script.gone", "Gone", None, False, "living_room"), TV,
                                     QuickAction("script.gone_too", "Gone", None, False, None)))
    assert [s["id"] for s in build_model(home(), settings, "en", room="living_room")["shortcuts"]] == ["script.tv_on"]


def test_home_lists_other_rooms_overview_first():
    model = build_model(home(), SETTINGS, "en", room="kitchen")
    # The room itself is not in Home; the bedroom has nothing to summarise.
    assert [e["id"] for e in model["home"]] == ["_home", "living_room"]
    values = build_values(home(), model, "living_room", "carousel")
    assert values["summary"]["temp"] == 21.5
    assert values["summary"]["media"] == {"state": "idle"}
    assert values["summary"]["light"] == {"on": True, "brightness": 50}
    overview = build_values(home(), model, "_home", "carousel")["overview"]
    assert (overview["player"], overview["player_state"], overview["title"]) == ("Kitchen", "playing", "Song K")


def test_launcher_values_bundle_summary_media_light():
    snap = home()
    model = build_model(snap, SETTINGS, "en", room="living_room")
    values = build_values(snap, model, "living_room", "launcher")
    assert values.pop("overview") == build_values(snap, model, "_home", "overview")["overview"]
    assert values == {
        "area": "living_room", "view": "launcher",
        "summary": {"temp": 21.5, "media": {"state": "idle"}, "light": {"on": True, "brightness": 50}},
        "media": {"state": "idle", "volume": 20},
        "light": {"targets": [{"on": True, "brightness": 50, "scene": None}]},
    }
    # Only the parts the room has.
    bare = home(entities_by_area={"living_room": ["light.x"]})
    values = build_values(bare, build_model(bare, SETTINGS, "en", room="living_room"), "living_room", "launcher")
    assert set(values) == {"area", "view", "summary", "overview", "light"}


def test_start_view_options_and_migration():
    model = build_model(home(), SETTINGS, "en", room="living_room")
    assert start_view_options(model) == ["last", "launcher", "app:shortcuts", "app:media", "app:light",
                                         "app:room", "app:home"]
    for old in ("mode:media", "kitchen/light", "_home", "", "app:covers"):
        assert read_start_view(old) == "last", old
    for kept in ("last", "launcher", "app:shortcuts", "app:media", "app:light", "app:room", "app:screen",
                 "app:home"):
        assert read_start_view(kept) == kept


def test_start_view_options_omit_absent_apps():
    snap = home(entities_by_area={"living_room": ["light.x"]})
    model = build_model(snap, KnobSettings(), "en", room="living_room")
    assert start_view_options(model) == ["last", "launcher", "app:light", "app:home"]
    assert start_view_options(build_model(home(), SETTINGS, "en", room=None)) == ["last", "launcher", "app:home"]


@pytest.fixture
def custom(request):
    request.getfixturevalue("enable_custom_integrations")


async def test_area_change_rebuilds_model(hass, custom):
    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers import device_registry as dr

    ctx = await make_setup(hass)
    await go_online(ctx)
    assert ctx.knob.last("set_model")["room"]["id"] == ctx.lounge.id
    await later(hass, 1)
    ctx.knob.clear()
    bedroom = ar.async_get(hass).async_create("Bedroom")
    dr.async_get(hass).async_update_device(ctx.device.id, area_id=bedroom.id)
    await hass.async_block_till_done()
    await later(hass, 0.3)
    model = ctx.knob.last("set_model")
    assert model["room"] == {"id": bedroom.id, "label": "Bedroom", "climate": False}
    assert "media" not in model and model["home"][1]["id"] == ctx.lounge.id
    # Out of every area: Home only.
    dr.async_get(hass).async_update_device(ctx.device.id, area_id=None)
    await hass.async_block_till_done()
    await later(hass, 0.3)
    assert ctx.knob.last("set_model")["room"] is None
    assert ctx.entry.runtime_data.knob_area() is None


@pytest.mark.parametrize(("lang", "text"), [
    ("en", "Connect the charger"), ("de", "Ladegerät anschließen"), ("pl", "Podłącz ładowarkę")])
def test_battery_empty_string(lang, text):
    assert build_model(home(), SETTINGS, lang, room="living_room")["strings"]["battery_empty"] == text


@pytest.mark.parametrize(("lang", "text"), [("en", "zones on"), ("de", "Zonen an"), ("pl", "strefy wł.")])
def test_zones_on_string(lang, text):
    # The knob writes "<zones_on>: N" (knob_ui.cpp), so no placeholder.
    assert build_model(home(), SETTINGS, lang, room="living_room")["strings"]["zones_on"] == text
