"""event_to_calls: a knob event -> the service calls it means (invented names only)."""
import pytest

from custom_components.domosenso_knob.dispatch import event_to_calls
from custom_components.domosenso_knob.model import EntityState, KnobSettings

SETTINGS = KnobSettings()

MODEL = {
    "v": 1,
    "carousel": [{"id": "_home", "label": "Apartment"},
                 {"id": "living_room", "label": "Living room", "views": ["media", "light"]}],
    "media": {"living_room": {"entity": "media_player.living_room_speaker", "sources": ["Streaming", "TV"]}},
    "light": {"living_room": {"entity": "light.living_room",
                              "scenes": [{"id": "scene.living_room_relax", "label": "Evening"}]}},
    "actions": {
        "_home": [{"id": "script.movie_night", "label": "Movie", "icon": None, "confirm": False},
                  {"id": "scene.all_off", "label": "All off", "icon": None, "confirm": True},
                  {"id": "button.doorbell_chime", "label": "Chime", "icon": None, "confirm": False},
                  {"id": "automation.evening_mode", "label": "Evening", "icon": None, "confirm": False}],
        "living_room": [{"id": "input_button.lamp_cycle", "label": "Cycle", "icon": None, "confirm": False}],
    },
}


def event(kind, view="media", target="", value=0, area="living_room"):
    return {"knob": "knob-one", "area": area, "view": view, "kind": kind, "target": target, "value": value}


def test_turn_media_sets_volume():
    assert event_to_calls(event("turn", value=34), MODEL, SETTINGS) == [
        ("media_player", "volume_set", {"entity_id": "media_player.living_room_speaker", "volume_level": 0.34})]


def test_volume_clamped():
    high = event_to_calls(event("turn", value=130), MODEL, SETTINGS)
    low = event_to_calls(event("turn", value=-5), MODEL, SETTINGS)
    assert high[0][2]["volume_level"] == 1.0
    assert low[0][2]["volume_level"] == 0.0


def test_turn_value_as_string():
    # ESPHome's homeassistant.event sends its data as strings.
    assert event_to_calls(event("turn", value="20"), MODEL, SETTINGS)[0][2]["volume_level"] == 0.2
    assert event_to_calls(event("turn", value="loud"), MODEL, SETTINGS) == []


def test_turn_light_sets_brightness():
    assert event_to_calls(event("turn", view="light", value=55), MODEL, SETTINGS) == [
        ("light", "turn_on", {"entity_id": "light.living_room", "brightness_pct": 55})]


def test_turn_light_zero_turns_off():
    assert event_to_calls(event("turn", view="light", value=0), MODEL, SETTINGS) == [
        ("light", "turn_off", {"entity_id": "light.living_room"})]
    assert event_to_calls(event("turn", view="light", value=-3), MODEL, SETTINGS) == [
        ("light", "turn_off", {"entity_id": "light.living_room"})]


@pytest.mark.parametrize(("target", "service"), [
    ("play", "media_play_pause"), ("next", "media_next_track"), ("prev", "media_previous_track")])
def test_tap_play_pause(target, service):
    assert event_to_calls(event("tap", target=target), MODEL, SETTINGS) == [
        ("media_player", service, {"entity_id": "media_player.living_room_speaker"})]


def test_tap_play_on_off_player_turns_it_on():
    states = {"media_player.living_room_speaker": EntityState("off")}
    assert event_to_calls(event("tap", target="play"), MODEL, SETTINGS, states=states) == [
        ("media_player", "turn_on", {"entity_id": "media_player.living_room_speaker"})]
    assert event_to_calls(event("tap", target="next"), MODEL, SETTINGS, states=states) == []


@pytest.mark.parametrize(("area", "target", "call", "extra"), [
    ("_home", "script.movie_night", ("script", "turn_on"), {}),
    ("_home", "scene.all_off", ("scene", "turn_on"), {}),
    ("_home", "button.doorbell_chime", ("button", "press"), {}),
    ("living_room", "input_button.lamp_cycle", ("input_button", "press"), {}),
    # The automation's own conditions still apply.
    ("_home", "automation.evening_mode", ("automation", "trigger"), {"skip_condition": False}),
])
def test_action_by_domain(area, target, call, extra):
    assert event_to_calls(event("action", view="actions", target=target, area=area), MODEL, SETTINGS) == [
        (*call, {"entity_id": target, **extra})]


def test_action_unknown_entity_calls_nothing():
    assert event_to_calls(event("action", target="script.not_in_model"), MODEL, SETTINGS) == []
    assert event_to_calls(event("action", target=""), MODEL, SETTINGS) == []


def test_light_scene_action():
    assert event_to_calls(event("action", view="light", target="scene.living_room_relax"), MODEL, SETTINGS) == [
        ("scene", "turn_on", {"entity_id": "scene.living_room_relax"})]


@pytest.mark.parametrize("state", ["unavailable", "unknown", "off"])
def test_turn_on_unavailable_player_calls_nothing(state):
    states = {"media_player.living_room_speaker": EntityState(state)}
    assert event_to_calls(event("turn", value=40), MODEL, SETTINGS, states=states) == []


def test_turn_on_unavailable_light_calls_nothing():
    states = {"light.living_room": EntityState("unavailable")}
    assert event_to_calls(event("turn", view="light", value=40), MODEL, SETTINGS, states=states) == []


def test_source_action():
    assert event_to_calls(event("action", target="source:TV"), MODEL, SETTINGS) == [
        ("media_player", "select_source", {"entity_id": "media_player.living_room_speaker", "source": "TV"})]
    assert event_to_calls(event("action", target="source:Radio"), MODEL, SETTINGS) == []


@pytest.mark.parametrize("kind", ["hold", "swipe", "focus"])
def test_local_navigation_calls_nothing(kind):
    assert event_to_calls(event(kind, target="enter"), MODEL, SETTINGS) == []


def test_unknown_area_calls_nothing():
    assert event_to_calls(event("turn", value=40, area="attic"), MODEL, SETTINGS) == []
