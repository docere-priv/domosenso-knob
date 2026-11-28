"""The menu's modes in the model, the Climate & air values, the media pseudo-area and the per-room
settings applied in build_model. Invented names only."""
import copy
import logging

import pytest

from custom_components.domosenso_knob.dispatch import event_to_calls
from custom_components.domosenso_knob.model import (
    KnobSettings, QuickAction, build_model, resolve_media_area, snapshot_from_dict)
from custom_components.domosenso_knob.store import AREA_DEFAULTS, DEFAULTS
from custom_components.domosenso_knob.values import build_values

from .knob_env import go_online, later, make_setup

SETTINGS = KnobSettings()


def st(state, **attrs):
    return {"state": str(state), "attributes": attrs}


def home(**extra):
    """Den (speaker, lamp, two scenes, a climate sensor), Study (lamp, air monitor), Porch (outside,
    a temperature), Attic (nothing)."""
    raw = {
        "areas": [{"id": "den", "name": "Den"}, {"id": "porch", "name": "Porch"},
                  {"id": "study", "name": "Study"}, {"id": "attic", "name": "Attic"}],
        "entities_by_area": {
            "den": ["media_player.den_speaker", "light.den", "scene.den_read", "scene.den_film",
                    "sensor.den_temperature", "sensor.den_humidity"],
            "study": ["light.study", "media_player.study_radio", "sensor.study_co2"],
            "porch": ["sensor.porch_temperature"],
        },
        "states": {
            "media_player.den_speaker": st("paused", friendly_name="Den speaker"),
            "media_player.study_radio": st("idle", friendly_name="Study radio"),
            "media_player.hall_tv": st("idle", friendly_name="Hall TV"),
            "light.den": st("on", brightness=128), "light.study": st("off"),
            "scene.den_read": st("unknown", friendly_name="Read"),
            "scene.den_film": st("unknown", friendly_name="Film"),
            "sensor.den_temperature": st("22.5", device_class="temperature"),
            "sensor.den_humidity": st("48", device_class="humidity"),
            "sensor.study_co2": st("950", device_class="carbon_dioxide"),
            "sensor.porch_temperature": st("7", device_class="temperature"),
        },
        "rooms": [],
        "store": {"areas": {"porch": {"type": "outside"}}},
    }
    for key, value in extra.items():
        if key == "states":
            raw["states"].update(value)
        else:
            raw[key] = value
    return snapshot_from_dict(raw)


def with_settings(snapshot, areas=None, **top):
    data = copy.deepcopy(DEFAULTS)
    for area_id, area in (areas or {}).items():
        data["areas"][area_id] = {**AREA_DEFAULTS, **area}
    data.update(top)
    return snapshot.__class__(**{**snapshot.__dict__, "settings": data})


def ids(model):
    return [c["id"] for c in model["carousel"]]


# --- modes (Review Focus 1) ----------------------------------------------------------------------


def test_model_modes_omit_empty():
    model = build_model(home(), SETTINGS, "en")
    assert model["modes"] == ["rooms", "climate", "media", "lights"]
    # No climate sensors, no players: those modes go, the menu greys them.
    bare = snapshot_from_dict({
        "areas": [{"id": "den", "name": "Den"}], "entities_by_area": {"den": ["light.den"]},
        "states": {"light.den": st("on")}})
    assert build_model(bare, SETTINGS, "en")["modes"] == ["rooms", "lights"]
    # Every room hidden: nothing at all.
    hidden = with_settings(home(), {a: {"visible": False} for a in ("den", "study", "porch", "attic")})
    model = build_model(hidden, SETTINGS, "en")
    assert model["modes"] == [] and ids(model) == ["_home"]
    assert model["climate_rooms"] == [] and model["light_rooms"] == []


def test_climate_rooms_outside_last():
    model = build_model(home(), SETTINGS, "en")
    assert model["climate_rooms"] == [
        {"id": "den", "label": "Den", "outside": False},
        {"id": "study", "label": "Study", "outside": False},
        {"id": "porch", "label": "Porch", "outside": True}]
    assert model["light_rooms"] == ["den", "study"]
    views = {c["id"]: c.get("views") for c in model["carousel"]}
    assert views["den"] == ["media", "light", "climate"] and views["porch"] == ["climate"]
    assert "attic" not in views


def test_climate_from_rooms_input_sensors():
    snap = home(rooms=[{"id": "front", "area": "attic", "climate": {"temperature": "sensor.attic_t"},
                        "air": {"score": "sensor.attic_score"}}],
                states={"sensor.attic_t": st("19"), "sensor.attic_score": st("85")})
    assert "attic" in [r["id"] for r in build_model(snap, SETTINGS, "en")["climate_rooms"]]


def thresholds(**values):
    return {f"input_number.{k}": st(v) for k, v in values.items()}


def test_values_climate_levels():
    limits = thresholds(climate_air_co2_fair=800, climate_air_co2_poor=1200,
                        climate_air_score_fair=80, climate_air_score_poor=60,
                        climate_air_den_temp_low=20, climate_air_den_temp_high=24)

    base = home()

    def climate(area, **states):
        # A new reading keeps the sensor's attributes (its device class).
        changed = {k: {"state": v, "attributes": dict(base.states[k].attributes)} for k, v in states.items()}
        snap = home(states={**limits, **changed})
        return build_values(snap, build_model(snap, SETTINGS, "en"), area, "climate")["climate"]

    # Only the keys the room has.
    assert climate("den") == {"temp": 22.5, "humidity": 48, "levels": {}, "level": "good", "air_level": None}
    assert climate("den", **{"sensor.den_temperature": "26"})["level"] == "poor"
    assert climate("study")["level"] == "fair"  # CO2 950: from fair
    assert climate("study", **{"sensor.study_co2": "1300"})["level"] == "poor"
    assert climate("study", **{"sensor.study_co2": "700"}) == {"co2": 700, "levels": {"co2": "good"}, "level": "good",
                                                               "air_level": "good"}
    # No limits for the porch: no level.
    assert climate("porch") == {"temp": 7, "levels": {}, "level": None, "air_level": None}
    # The score is better when higher (falling): 70 is fair.
    snap = home(rooms=[{"id": "study", "air": {"score": "sensor.study_score"}}],
                states={**limits, "sensor.study_score": st("70")})
    values = build_values(snap, build_model(snap, SETTINGS, "en"), "study", "climate")["climate"]
    assert values["score"] == 70 and values["level"] == "fair"


def test_values_climate_without_thresholds_is_null():
    snap = home()
    assert build_values(snap, build_model(snap, SETTINGS, "en"), "den", "climate")["climate"]["level"] is None


# --- the media pseudo-area ------------------------------------------------------------------------


def test_media_pseudo_area_prefers_playing():
    snap = home(states={"media_player.study_radio": st("playing", friendly_name="Study radio")})
    model = build_model(snap, SETTINGS, "en")
    assert resolve_media_area(model, snap.states, last="den") == "study"
    values = build_values(snap, model, "_media", "media", media_last="den")
    assert values["area"] == "_media" and values["view"] == "media"
    assert values["media"]["state"] == "playing" and values["media"]["area_label"] == "Study"
    assert values["media"]["area"] == "study"


def test_media_pseudo_area_falls_back_to_last_then_first():
    snap = home()  # nothing playing
    model = build_model(snap, SETTINGS, "en")
    assert resolve_media_area(model, snap.states, last="study") == "study"
    assert build_values(snap, model, "_media", "media", media_last="study")["media"]["area_label"] == "Study"
    assert resolve_media_area(model, snap.states, last=None) == "den"
    assert resolve_media_area(model, snap.states, last="gone_area") == "den"
    empty = build_model(with_settings(snap, {"den": {"visible": False}, "study": {"visible": False}}), SETTINGS, "en")
    assert resolve_media_area(empty, snap.states, last=None) is None
    assert "media" not in empty["modes"]


def test_dispatch_media_pseudo_area_turns_volume_of_resolved_player():
    snap = home(states={"media_player.study_radio": st("playing")})
    model = build_model(snap, SETTINGS, "en")
    event = {"area": "_media", "view": "media", "kind": "turn", "target": "", "value": "40"}
    assert event_to_calls(event, model, SETTINGS, states=snap.states, media_last="den") == [
        ("media_player", "volume_set", {"entity_id": "media_player.study_radio", "volume_level": 0.4})]
    tap = {**event, "kind": "tap", "target": "next"}
    quiet = home()
    assert event_to_calls(tap, build_model(quiet, SETTINGS, "en"), SETTINGS, states=quiet.states,
                          media_last="den") == [
        ("media_player", "media_next_track", {"entity_id": "media_player.den_speaker"})]


# --- per-room settings in the model ---------------------------------------------------------------


def test_favourite_scenes_order_and_filter():
    snap = with_settings(home(), {"den": {"scenes": ["scene.den_film", "scene.gone", "scene.den_read"]}})
    scenes = build_model(snap, SETTINGS, "en")["light"]["den"]["scenes"]
    assert [s["id"] for s in scenes] == ["scene.den_film", "scene.den_read"]
    # An empty list is the default, as None: all of them, the default order (no favourites left
    # must not leave the Lights tap with nothing).
    empty = build_model(with_settings(home(), {"den": {"scenes": []}}), SETTINGS, "en")["light"]["den"]["scenes"]
    assert [s["id"] for s in empty] == ["scene.den_read", "scene.den_film"]
    default = build_model(with_settings(home(), {"den": {"scenes": None}}), SETTINGS, "en")["light"]["den"]["scenes"]
    assert [s["id"] for s in default] == ["scene.den_read", "scene.den_film"]


def test_media_player_override():
    snap = with_settings(home(), {"den": {"media_player": "media_player.hall_tv"}})
    assert build_model(snap, SETTINGS, "en")["media"]["den"]["entity"] == "media_player.hall_tv"
    # An override Home Assistant has no state for (yet): the default player.
    snap = with_settings(home(), {"den": {"media_player": "media_player.not_there"}})
    assert build_model(snap, SETTINGS, "en")["media"]["den"]["entity"] == "media_player.den_speaker"


def test_hidden_area_absent_everywhere():
    settings = KnobSettings(actions=(QuickAction("scene.den_read", "Read", area="den"),))
    for hide in ({"visible": False}, {"views": []}):  # empty views == hidden
        model = build_model(with_settings(home(), {"den": hide}), settings, "en")
        assert "den" not in ids(model)
        assert "den" not in model["media"] and "den" not in model["light"]
        assert "den" not in model["actions"]
        assert "den" not in [r["id"] for r in model["climate_rooms"]]
        assert "den" not in model["light_rooms"]


def test_views_setting_limits_room_views():
    model = build_model(with_settings(home(), {"den": {"views": ["climate", "light"]}}), SETTINGS, "en")
    assert {c["id"]: c.get("views") for c in model["carousel"]}["den"] == ["light", "climate"]
    # The views govern the modes too: no media view, not in the Media mode.
    assert "den" not in model["media"]
    assert resolve_media_area(model, home().states, last="den") == "study"
    model = build_model(with_settings(home(), {"den": {"views": ["media"]}}), SETTINGS, "en")
    assert "den" not in model["light_rooms"] and "den" not in [r["id"] for r in model["climate_rooms"]]
    assert "den" not in model["light"]


def test_position_orders_rooms_then_default_order():
    snap = with_settings(home(), {"porch": {"position": -1}, "den": {"position": 1}, "study": {"position": 1}})
    assert ids(build_model(snap, SETTINGS, "en")) == ["_home", "porch", "den", "study"]
    snap = with_settings(home(), {"study": {"position": 0}, "den": {"position": 0}})
    assert ids(build_model(snap, SETTINGS, "en")) == ["_home", "den", "porch", "study"]


def test_strings_have_menu_keys():
    for lang in ("en", "de", "pl"):
        strings = build_model(home(), SETTINGS, lang)["strings"]
        for key in ("menu_rooms", "menu_climate", "menu_media", "menu_lights", "wheel_hint", "level_good",
                    "level_fair", "level_poor", "state_playing", "state_paused", "state_idle", "state_off"):
            assert strings[key], (lang, key)


# --- against Home Assistant -----------------------------------------------------------------------


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(request):
    if "hass" in request.fixturenames:
        request.getfixturevalue("enable_custom_integrations")
    yield


async def test_source_list_follows_active_player(hass):
    ctx = await make_setup(hass)
    speaker = "media_player.lounge_speaker"
    hass.states.async_set(speaker, "playing", {"volume_level": 0.3, "supported_features": 2048,
                                               "source_list": ["Radio", "TV"]})
    await go_online(ctx)
    await later(hass, 1)
    ctx.knob.clear()
    hass.states.async_set(speaker, "playing", {"volume_level": 0.3, "supported_features": 2048,
                                               "source_list": ["Radio", "TV", "Phono"]})
    await hass.async_block_till_done()
    await later(hass, 0.3)
    assert ctx.knob.kinds()[0] == "set_model"
    assert ctx.knob.last("set_model")["media"][ctx.lounge.id]["sources"] == ["Radio", "TV", "Phono"]
    # An overridden player outside any area: its sources follow too.
    hass.states.async_set("media_player.hall_tv", "idle", {"supported_features": 2048, "source_list": ["A", "B"]})
    await ctx.entry.runtime_data.async_update_store({"areas": {ctx.lounge.id: {"media_player": "media_player.hall_tv"}}})
    await later(hass, 1)
    ctx.knob.clear()
    hass.states.async_set("media_player.hall_tv", "idle", {"supported_features": 2048, "source_list": ["A", "C"]})
    await hass.async_block_till_done()
    await later(hass, 0.3)
    assert ctx.knob.last("set_model")["media"][ctx.lounge.id]["sources"] == ["A", "C"]


async def test_media_focus_records_last_area(hass):
    """The knob's own media focus is the last area used: the pseudo-area falls back to it."""
    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers import entity_registry as er

    from custom_components.domosenso_knob.const import EVENT_INPUT
    ctx = await make_setup(hass)
    study = ar.async_get(hass).async_create("Study")
    entry = er.async_get(hass).async_get_or_create("media_player", "demo", "study_radio",
                                                   suggested_object_id="study_radio")
    er.async_get(hass).async_update_entity(entry.entity_id, area_id=study.id)
    hass.states.async_set("media_player.lounge_speaker", "idle", {"volume_level": 0.3})
    hass.states.async_set(entry.entity_id, "idle", {"volume_level": 0.5})
    await go_online(ctx)
    await later(hass, 1)

    def focus(area):
        hass.bus.async_fire(EVENT_INPUT, {"device_id": ctx.device.id, "area": area, "view": "media",
                                          "kind": "focus", "target": "", "value": "0"})

    focus(study.id)
    await hass.async_block_till_done()
    focus("_media")
    await hass.async_block_till_done()
    values = ctx.knob.last("set_values")
    assert values["area"] == "_media" and values["media"]["area_label"] == "Study"
    assert values["media"]["volume"] == 50


async def test_start_view_mode_options(hass):
    ctx = await make_setup(hass)
    options = hass.states.get("select.knob_one_start_view").attributes["options"]
    assert {"mode:rooms", "mode:climate", "mode:media", "mode:lights"} <= set(options)
    await hass.services.async_call("select", "select_option", {"entity_id": "select.knob_one_start_view",
                                                               "option": "mode:media"}, blocking=True)
    await go_online(ctx)
    assert ctx.knob.last("set_settings")["start_view"] == "mode:media"
    assert ctx.knob.last("set_values")["area"] == "_media"


async def test_gone_entity_registered_but_without_state_is_not_warned(hass, caplog):
    """At a Home Assistant start an entity is in the registry before its state: not gone, and while
    Home Assistant starts its fallback to the default player warns nothing."""
    from homeassistant.core import CoreState
    from homeassistant.helpers import entity_registry as er
    ctx = await make_setup(hass)
    await go_online(ctx)
    er.async_get(hass).async_get_or_create("media_player", "demo", "hall_tv", suggested_object_id="hall_tv")
    caplog.set_level(logging.WARNING)
    coordinator = ctx.entry.runtime_data
    hass.set_state(CoreState.starting)
    await coordinator.async_update_store({"areas": {ctx.lounge.id: {"media_player": "media_player.hall_tv"}}})
    assert coordinator.store_data["areas"][ctx.lounge.id]["media_player"] == "media_player.hall_tv"
    assert coordinator.model["media"][ctx.lounge.id]["entity"] == "media_player.lounge_speaker"
    assert not [r for r in caplog.records if r.levelname == "WARNING" and "hall_tv" in r.getMessage()]
    hass.set_state(CoreState.running)
    # Its state arrives: the model takes it.
    hass.states.async_set("media_player.hall_tv", "idle")
    await hass.async_block_till_done()
    await later(hass, 0.3)
    assert coordinator.model["media"][ctx.lounge.id]["entity"] == "media_player.hall_tv"
    assert not [r for r in caplog.records if r.levelname == "WARNING" and "hall_tv" in r.getMessage()]


async def test_unavailable_override_falls_back_and_warns_once(hass, caplog):
    ctx = await make_setup(hass)
    await go_online(ctx)
    coordinator = ctx.entry.runtime_data
    hass.states.async_set("media_player.hall_tv", "idle")
    await coordinator.async_update_store({"areas": {ctx.lounge.id: {"media_player": "media_player.hall_tv"}}})
    assert coordinator.model["media"][ctx.lounge.id]["entity"] == "media_player.hall_tv"
    caplog.set_level(logging.WARNING)
    hass.states.async_set("media_player.hall_tv", "unavailable")
    await hass.async_block_till_done()
    await later(hass, 0.3)
    await coordinator.async_update_store({"radar": {"enabled": False}})  # one more rebuild
    assert coordinator.model["media"][ctx.lounge.id]["entity"] == "media_player.lounge_speaker"
    notes = [r for r in caplog.records if r.levelname == "WARNING" and "hall_tv" in r.getMessage()]
    assert len(notes) == 1 and "unavailable" in notes[0].getMessage()


def test_media_resolution_is_sticky():
    snap = home(states={"media_player.den_speaker": st("playing"), "media_player.study_radio": st("playing")})
    model = build_model(snap, SETTINGS, "en")
    # Both play: the one shown stays; with none shown, the first.
    assert resolve_media_area(model, snap.states, last="study") == "study"
    assert resolve_media_area(model, snap.states, last=None) == "den"


async def test_media_turn_goes_to_shown_area(hass):
    """A turn after another player started, before the values push, goes to the player shown; and
    that player keeps the view while it plays."""
    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import async_mock_service

    from custom_components.domosenso_knob.const import EVENT_INPUT
    ctx = await make_setup(hass)
    study = ar.async_get(hass).async_create("Study")
    entry = er.async_get(hass).async_get_or_create("media_player", "demo", "study_radio",
                                                   suggested_object_id="study_radio")
    er.async_get(hass).async_update_entity(entry.entity_id, area_id=study.id)
    hass.states.async_set(entry.entity_id, "idle", {"volume_level": 0.5})
    hass.states.async_set("media_player.lounge_speaker", "playing", {"volume_level": 0.3})
    volume = async_mock_service(hass, "media_player", "volume_set")
    await go_online(ctx)
    await later(hass, 1)

    def fire(kind, value="0"):
        hass.bus.async_fire(EVENT_INPUT, {"device_id": ctx.device.id, "area": "_media", "view": "media",
                                          "kind": kind, "target": "", "value": value})

    fire("focus")
    await hass.async_block_till_done()
    assert ctx.knob.last("set_values")["media"]["area"] == ctx.lounge.id
    # The study's radio starts playing, and the lounge stops: before the push, the turn goes to the lounge.
    hass.states.async_set(entry.entity_id, "playing", {"volume_level": 0.5})
    hass.states.async_set("media_player.lounge_speaker", "paused", {"volume_level": 0.3})
    fire("turn", "40")
    await hass.async_block_till_done()
    assert volume[-1].data["entity_id"] == "media_player.lounge_speaker"
    # With the lounge playing again, the study's radio does not take the view.
    hass.states.async_set("media_player.lounge_speaker", "playing", {"volume_level": 0.3})
    await hass.async_block_till_done()
    await later(hass, 0.3)
    assert ctx.knob.last("set_values")["media"]["area"] == ctx.lounge.id


def test_values_climate_per_reading_levels():
    limits = thresholds(climate_air_co2_fair=800, climate_air_co2_poor=1200,
                        climate_air_score_fair=80, climate_air_score_poor=60,
                        climate_air_den_temp_low=20, climate_air_den_temp_high=24)
    snap = home(rooms=[{"id": "study", "air": {"score": "sensor.study_score", "pm2_5": "sensor.study_pm"}}],
                states={**limits, "sensor.study_score": st("85"), "sensor.study_pm": st("40")})
    climate = build_values(snap, build_model(snap, SETTINGS, "en"), "study", "climate")["climate"]
    # CO2 950 is fair, the score 85 good; PM2.5 has no limits: left out. The room is the worst.
    assert climate["levels"] == {"score": "good", "co2": "fair"}
    assert climate["level"] == "fair"
    # Temperature and humidity are not air readings: no `levels` entry, but they count for `level`.
    den = build_values(snap, build_model(snap, SETTINGS, "en"), "den", "climate")["climate"]
    assert den["levels"] == {} and den["level"] == "good"


def test_air_level_leaves_out_temperature_and_humidity():
    """A warm room with good air: the room's `level` is poor (temperature), its `air_level` good,
    so the knob's "Air" line does not say poor. The tile summary carries both."""
    limits = thresholds(climate_air_co2_fair=800, climate_air_co2_poor=1200,
                        climate_air_study_temp_low=19, climate_air_study_temp_high=24)
    snap = home(rooms=[{"id": "study", "climate": {"temperature": "sensor.study_t"}}],
                states={**limits, "sensor.study_t": st("30", device_class="temperature"),
                        "sensor.study_co2": st("600", device_class="carbon_dioxide")})
    model = build_model(snap, SETTINGS, "en")
    climate = build_values(snap, model, "study", "climate")["climate"]
    assert climate["level"] == "poor" and climate["air_level"] == "good"
    tile = build_values(snap, model, "study", "carousel")["summary"]
    assert tile["level"] == "poor" and tile["air_level"] == "good"
    # The worst air reading wins.
    worse = home(rooms=[{"id": "study", "air": {"co2": "sensor.study_co2", "score": "sensor.study_score"}}],
                 states={**thresholds(climate_air_co2_fair=800, climate_air_co2_poor=1200,
                                      climate_air_score_fair=80, climate_air_score_poor=60),
                         "sensor.study_co2": st("1300"), "sensor.study_score": st("85")})
    assert build_values(worse, build_model(worse, SETTINGS, "en"), "study", "climate")["climate"]["air_level"] == "poor"
    # No air reading with limits: no air_level in the summary.
    assert "air_level" not in summary(home(), "den")


def test_strings_have_climate_screen_keys():
    expected = {"en": ("humidity", "Air", "outside"), "de": ("Luftfeuchte", "Luft", "draußen"),
                "pl": ("wilgotność", "Powietrze", "na zewnątrz")}
    for lang, (humidity, air, outside) in expected.items():
        strings = build_model(home(), SETTINGS, lang)["strings"]
        assert (strings["humidity"], strings["air"], strings["outside"]) == (humidity, air, outside)
        # The lower-case level words after the air word, the strings' own (the knob maps no case).
        for level in ("good", "fair", "poor"):
            assert strings[f"level_{level}_lc"] == strings[f"level_{level}"].lower()


def summary(snap, area, view="carousel"):
    return build_values(snap, build_model(snap, SETTINGS, "en"), area, view).get("summary")


def test_carousel_summary_full_room():
    limits = thresholds(climate_air_den_temp_low=20, climate_air_den_temp_high=24)
    snap = home(states={**limits,
                        "sensor.den_temperature": st("22.46", device_class="temperature"),
                        "sensor.den_humidity": st("48.6", device_class="humidity"),
                        "media_player.den_speaker": st("playing", media_title="Song A"),
                        "light.den": st("on", brightness=128)})
    assert summary(snap, "den") == {"temp": 22.5, "humidity": 49, "level": "good",
                                    "media": {"state": "playing", "title": "Song A"},
                                    "light": {"on": True, "brightness": 50}}
    # An idle player: its state, no title.
    idle = home(states={"media_player.den_speaker": st("idle", media_title="stale")})
    assert summary(idle, "den")["media"] == {"state": "idle"}
    # No thresholds: no level.
    assert "level" not in summary(home(), "den")


def test_carousel_summary_light_only_room():
    snap = home(states={"light.study": st("off")},
                entities_by_area={"den": [], "study": ["light.study"], "porch": []})
    assert summary(snap, "study") == {"light": {"on": False}}


def test_carousel_summary_climate_only_room():
    assert summary(home(), "porch") == {"temp": 7}


def test_no_summary_for_other_views():
    for view in ("media", "light", "climate"):
        assert summary(home(), "den", view) is None
    assert summary(home(), "_home", "overview") is None


async def test_summary_change_pushes_values(hass):
    from custom_components.domosenso_knob.const import EVENT_INPUT
    ctx = await make_setup(hass)
    await go_online(ctx)
    hass.bus.async_fire(EVENT_INPUT, {"device_id": ctx.device.id, "area": ctx.lounge.id, "view": "carousel",
                                      "kind": "focus", "target": "", "value": "0"})
    await hass.async_block_till_done()
    assert ctx.knob.last("set_values")["summary"]["light"] == {"on": True, "brightness": 50}
    ctx.knob.clear()
    hass.states.async_set("light.lounge", "off", {"friendly_name": "Lounge"})
    await hass.async_block_till_done()
    await later(hass, 0.3)
    assert ctx.knob.last("set_values")["summary"]["light"] == {"on": False}


def test_climate_rooms_cut_inside_first():
    """Above 16 climate rooms the inside rooms are cut, the outside one stays (last)."""
    areas = [{"id": f"room{i}", "name": f"Room {i}"} for i in range(20)] + [{"id": "yard", "name": "Yard"}]
    by_area = {a["id"]: [f"sensor.{a['id']}_t"] for a in areas}
    states = {f"sensor.{a['id']}_t": st("20", device_class="temperature") for a in areas}
    snap = home(areas=areas, entities_by_area=by_area, states=states, store={"areas": {"yard": {"type": "outside"}}})
    rooms = build_model(snap, SETTINGS, "en")["climate_rooms"]
    assert len(rooms) == 16
    assert rooms[-1] == {"id": "yard", "label": "Yard", "outside": True}
    assert [r["id"] for r in rooms[:-1]] == [f"room{i}" for i in range(15)]
