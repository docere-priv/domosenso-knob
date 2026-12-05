"""event_to_calls: a knob event -> the service calls it means (invented names only)."""
import pytest

from custom_components.domosenso_knob.dispatch import event_to_calls
from custom_components.domosenso_knob.model import EntityState, KnobSettings

SETTINGS = KnobSettings()

MODEL = {
    "v": 2,
    "room": {"id": "living_room", "label": "Living room", "climate": False},
    "apps": ["shortcuts", "media", "light", "home"],
    "media": {"entity": "media_player.living_room_speaker", "sources": ["Streaming", "TV"]},
    "light": {"targets": [{"entity": "light.living_room", "label": "Living room", "on_scene": None,
                           "scenes": [{"id": "scene.living_room_relax", "label": "Evening"}]}]},
    # The room's quick actions, then the apartment's.
    "shortcuts": [{"id": "input_button.lamp_cycle", "label": "Cycle", "icon": None, "confirm": False},
                  {"id": "script.movie_night", "label": "Movie", "icon": None, "confirm": False},
                  {"id": "scene.all_off", "label": "All off", "icon": None, "confirm": True},
                  {"id": "button.doorbell_chime", "label": "Chime", "icon": None, "confirm": False},
                  {"id": "automation.evening_mode", "label": "Evening", "icon": None, "confirm": False}],
    "home": [{"id": "_home", "label": "Apartment"}],
}


def event(kind, view="media", target="", value=0, area="living_room"):
    if view == "light" and kind == "turn" and not target:
        target = "light.living_room"  # a light turn names its target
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


@pytest.mark.parametrize(("target", "call", "extra"), [
    ("script.movie_night", ("script", "turn_on"), {}),
    ("scene.all_off", ("scene", "turn_on"), {}),
    ("button.doorbell_chime", ("button", "press"), {}),
    ("input_button.lamp_cycle", ("input_button", "press"), {}),
    # The automation's own conditions still apply.
    ("automation.evening_mode", ("automation", "trigger"), {"skip_condition": False}),
])
def test_action_by_domain(target, call, extra):
    assert event_to_calls(event("action", view="shortcuts", target=target), MODEL, SETTINGS) == [
        (*call, {"entity_id": target, **extra})]


@pytest.mark.parametrize("area", ["_home", "_media", "kitchen"])
def test_events_outside_the_room_call_nothing(area):
    # Every call is the room's: v1's Media pseudo-area and other areas are refused.
    assert event_to_calls(event("action", view="shortcuts", target="script.movie_night", area=area),
                          MODEL, SETTINGS) == []
    assert event_to_calls(event("turn", value=40, area=area), MODEL, SETTINGS) == []


def test_model_without_room_calls_nothing():
    no_room = {"v": 2, "room": None, "apps": ["home"], "home": [{"id": "_home", "label": "Apartment"}]}
    assert event_to_calls(event("turn", value=40), no_room, SETTINGS) == []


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


# --- a light group: the scene's ratios are kept ----------------------------------------------------

MEMBERS = ["light.lr_ceiling", "light.lr_floor", "light.lr_desk", "light.lr_shelf"]


def pct(value):
    return round(value * 255 / 100)


def group_states(group_state="on", group_pct=40, members=None):
    """A Hue room group: two of four members on (20 % and 60 %), the group showing their mean."""
    members = members if members is not None else {"light.lr_ceiling": 20, "light.lr_desk": 60}
    states = {"light.living_room": EntityState(group_state, {
        "entity_id": MEMBERS, "is_hue_group": True, "hue_type": "room",
        **({"brightness": pct(group_pct)} if group_state == "on" else {})})}
    for member in MEMBERS:
        if member in members:
            states[member] = EntityState("on", {"brightness": pct(members[member])})
        else:
            states[member] = EntityState("off", {})
    return states


def test_turn_group_keeps_scene_ratios():
    calls = event_to_calls(event("turn", view="light", value=50), MODEL, SETTINGS, states=group_states())
    assert calls == [("light", "turn_on", {"entity_id": "light.lr_ceiling", "brightness_pct": 30}),
                     ("light", "turn_on", {"entity_id": "light.lr_desk", "brightness_pct": 70})]
    # The off members are never turned on.
    assert not any(c[2]["entity_id"] in ("light.lr_floor", "light.lr_shelf") for c in calls)


def test_turn_group_clamps_members():
    up = event_to_calls(event("turn", view="light", value=90), MODEL, SETTINGS, states=group_states())
    assert [c[2]["brightness_pct"] for c in up] == [70, 100]
    down = event_to_calls(event("turn", view="light", value=10), MODEL, SETTINGS, states=group_states())
    assert [c[2]["brightness_pct"] for c in down] == [1, 30]


def test_turn_group_members_with_same_target_share_a_call():
    states = group_states(group_pct=30, members={"light.lr_ceiling": 30, "light.lr_desk": 30})
    assert event_to_calls(event("turn", view="light", value=45), MODEL, SETTINGS, states=states) == [
        ("light", "turn_on", {"entity_id": ["light.lr_ceiling", "light.lr_desk"], "brightness_pct": 45})]


def test_turn_group_off_turns_group_on():
    states = group_states(group_state="off", members={})
    assert event_to_calls(event("turn", view="light", value=50), MODEL, SETTINGS, states=states) == [
        ("light", "turn_on", {"entity_id": "light.living_room", "brightness_pct": 50})]


def test_turn_group_zero_turns_group_off():
    assert event_to_calls(event("turn", view="light", value=0), MODEL, SETTINGS, states=group_states()) == [
        ("light", "turn_off", {"entity_id": "light.living_room"})]


def test_turn_single_light_unchanged():
    states = {"light.living_room": EntityState("on", {"brightness": pct(20)})}
    assert event_to_calls(event("turn", view="light", value=50), MODEL, SETTINGS, states=states) == [
        ("light", "turn_on", {"entity_id": "light.living_room", "brightness_pct": 50})]


def _toggle(states=None, view="light"):
    return event_to_calls(event("tap", view=view, target="toggle:light.living_room"), MODEL, SETTINGS, states=states)


def test_light_tap_toggle_on_turns_off():
    states = {"light.living_room": EntityState("on", {"brightness": 128})}
    assert _toggle(states) == [("light", "turn_off", {"entity_id": "light.living_room"})]


def test_light_tap_toggle_off_turns_on_without_brightness():
    states = {"light.living_room": EntityState("off", {})}
    assert _toggle(states) == [("light", "turn_on", {"entity_id": "light.living_room"})]


@pytest.mark.parametrize("state", ["unavailable", "unknown"])
def test_light_toggle_unavailable_no_call(state):
    assert _toggle({"light.living_room": EntityState(state, {})}) == []
    assert _toggle({}) == []  # the light is not in the states at all


def test_light_toggle_only_on_the_light_view():
    states = {"light.living_room": EntityState("on", {})}
    assert _toggle(states, view="scenes") == []


def test_swipes_stay_local_outside_the_screen_view():
    # Only the Screen app's swipes leave the knob; elsewhere a swipe is navigation.
    states = {"media_player.living_room_speaker": EntityState("playing", {})}
    for view in ("media", "light", "launcher"):
        assert event_to_calls(event("swipe", view=view, target="left"), MODEL, SETTINGS, states=states) == []


def test_screen_view_without_a_screen_calls_nothing():
    # A model without `screen` (no screen found, or set to none): the Screen app's events call nothing,
    # and a screen view's action is not taken for a shortcut.
    assert event_to_calls(event("action", view="screen", target="script.movie_night"), MODEL, SETTINGS) == []
    assert event_to_calls(event("tap", view="screen", target="play"), MODEL, SETTINGS) == []
