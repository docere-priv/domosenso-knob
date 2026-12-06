"""The Screen app: the knob drives a screen that offers the screen contract (the Ramka's
`sensor.<prefix>_screen`, `screen_contract: 1`). Invented names only."""
import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.domosenso_knob.const import EVENT_INPUT, MAX_SCREENS
from custom_components.domosenso_knob.coordinator import settings_from_options, start_view_options
from custom_components.domosenso_knob.dispatch import event_to_calls
from custom_components.domosenso_knob.model import (
    EntityState,
    KnobSettings,
    QuickAction,
    build_model,
    chosen_screen,
    screens,
    snapshot_from_dict,
)
from custom_components.domosenso_knob.values import build_values

from .knob_env import go_online, later, make_setup

SCREEN = "sensor.frame_screen"
OTHER = "sensor.hall_frame_screen"
LIST = [{"id": "climate", "label": "Climate", "icon": "mdi:thermometer"},
        {"id": "air", "label": "Air", "icon": "mdi:air-filter"},
        {"id": "photos", "label": "Photos", "icon": "mdi:image"}]


def st(state, **attrs):
    return {"state": str(state), "attributes": attrs}


def screen_state(state="climate", *, area="living_room", label="Frame", paused=False, views=False,
                 listed=None, contract=1, pausable=True):
    attrs = {"component": "ramka", "label": label, "area": area, "screens": LIST if listed is None else listed,
             "paused": paused, "views": views}
    if pausable is not None:
        attrs["pausable"] = pausable
    if contract is not None:
        attrs["screen_contract"] = contract
    return st(state, **attrs)


def raw_home(**screen_states):
    return {
        "areas": [{"id": "living_room", "name": "Living Room"}, {"id": "hall", "name": "Hall"}],
        "entities_by_area": {"living_room": ["media_player.x", "light.x"]},
        "states": {"media_player.x": st("idle", volume_level=0.2), "light.x": st("on", brightness=128),
                   "script.tv_on": st("off"), **screen_states},
        "rooms": [],
    }


def home(**screen_states):
    return snapshot_from_dict(raw_home(**screen_states))


def model_of(snapshot, settings=None):
    return build_model(snapshot, settings or KnobSettings(), "en", room="living_room")


def states_of(snapshot):
    return dict(snapshot.states)


def ev(kind, target="", view="screen", area="living_room"):
    return {"knob": "knob-one", "area": area, "view": view, "kind": kind, "target": target, "value": "0"}


# --- finding and choosing -------------------------------------------------------------------------


def test_screens_found_by_contract():
    snap = home(**{SCREEN: screen_state(),
                   "sensor.v2_screen": screen_state(contract=2),
                   "sensor.plain_screen": screen_state(contract=None),
                   "sensor.frame_temperature": screen_state()})
    assert [s["entity"] for s in screens(snap)] == [SCREEN]
    assert screens(snap)[0] == {"entity": SCREEN, "label": "Frame", "area": "living_room"}


@pytest.mark.parametrize(("contract", "found"), [
    (1, True), ("1", True), (" 1 ", True), (2, False), ("2", False), ("x", False), ("", False),
    (True, False), (None, False), ("1.5", False)])
def test_contract_may_arrive_as_text(contract, found):
    # A template sensor's attributes can come rendered as text: "1" is contract 1.
    snap = home(**{SCREEN: screen_state(contract=contract)})
    assert bool(screens(snap)) is found
    model = model_of(snap)
    assert ("screen" in model["apps"]) is found


def test_chosen_screen_prefers_the_knobs_area():
    both = {OTHER: screen_state(area="hall", label="Hall frame"), SCREEN: screen_state()}
    snap = home(**both)
    assert chosen_screen(snap, KnobSettings(), "living_room") == SCREEN
    assert chosen_screen(snap, KnobSettings(), "hall") == OTHER
    # None in the room: the first by entity id.
    assert chosen_screen(snap, KnobSettings(), "kitchen") == SCREEN
    assert chosen_screen(snap, KnobSettings(screen="none"), "living_room") is None
    assert chosen_screen(snap, KnobSettings(screen=OTHER), "living_room") == OTHER
    assert chosen_screen(home(), KnobSettings(), "living_room") is None


@pytest.mark.parametrize("lang,word", [("en", "Automatic"), ("de", "Automatisch"), ("pl", "Automatycznie")])
def test_screen_select_auto_label_says_the_rule(lang, word):
    """Automatic is the knob's room's screen, else the first (chosen_screen): the label names both,
    never "this room" alone, since a knob in a room without a screen drives the first."""
    import json
    from pathlib import Path

    path = Path(__file__).parent.parent / "custom_components" / "domosenso_knob" / "translations" / f"{lang}.json"
    label = json.loads(path.read_text(encoding="utf-8"))["entity"]["select"]["screen"]["state"]["auto"]
    assert label.startswith(word + ":")
    assert "(" not in label


def test_settings_read_the_screen_option():
    assert settings_from_options({}).screen == "auto"
    assert settings_from_options({"screen": "none"}).screen == "none"
    assert settings_from_options({"screen": SCREEN}).screen == SCREEN
    assert settings_from_options({"screen": "light.x"}).screen == "auto"
    assert settings_from_options({"screen": 3}).screen == "auto"


# --- the model ------------------------------------------------------------------------------------


def test_model_has_screen_app_before_home():
    model = model_of(home(**{SCREEN: screen_state()}), KnobSettings(actions=()))
    assert model["screen"] == {"entity": SCREEN, "label": "Frame"}
    assert model["apps"] == ["media", "light", "screen", "home"]
    tv = QuickAction("script.tv_on", "TV", None, False, "living_room")
    model = model_of(home(**{SCREEN: screen_state()}), KnobSettings(actions=(tv,)))
    assert model["apps"] == ["shortcuts", "media", "light", "screen", "home"]
    assert list(model)[-2:] == ["screen", "home"]
    # An unavailable sensor: no screen, no app.
    gone = model_of(home(**{SCREEN: st("unavailable")}), KnobSettings(screen=SCREEN))
    assert "screen" not in gone and "screen" not in gone["apps"]
    assert "screen" not in model_of(home(**{SCREEN: screen_state()}), KnobSettings(screen="none"))
    # A knob without a room: Home only.
    assert "screen" not in build_model(home(**{SCREEN: screen_state()}), KnobSettings(), "en", room=None)


def test_model_screen_label_falls_back():
    snap = home(**{SCREEN: screen_state(label=None)})
    assert model_of(snap)["screen"]["label"] == SCREEN
    snap = home(**{SCREEN: screen_state(label="x" * 60)})
    assert model_of(snap)["screen"]["label"] == "x" * 48


@pytest.mark.parametrize("lang", ["en", "de", "pl"])
def test_screen_strings_in_every_language(lang):
    strings = build_model(home(), KnobSettings(), lang, room="living_room")["strings"]
    for key in ("screen_off", "screen_controls", "screen_calendar", "screen_running", "screen_paused",
                "screen_music_plays", "screen_climate", "screen_air", "screen_plants", "screen_photos",
                "screen_status", "screen_music"):
        assert strings[key], key


# --- the values -----------------------------------------------------------------------------------


def test_screen_values():
    snap = home(**{SCREEN: screen_state("air", paused=True, views=True)})
    model = model_of(snap)
    values = build_values(snap, model, "living_room", "screen")
    assert values == {"area": "living_room", "view": "screen", "screen": {
        "state": "air", "paused": True, "pausable": True, "views": True, "screens": LIST}}
    # The launcher carries it too (its Screen preview).
    assert build_values(snap, model, "living_room", "launcher")["screen"] == values["screen"]
    # The six known screens are labelled in the knob's language; another keeps the sensor's label.
    many = [{"id": f"s{i}", "label": f"Screen {i}", "icon": "mdi:image"} for i in range(10)]
    snap = home(**{SCREEN: screen_state("off", listed=[{"id": "plants", "label": "Plants", "icon": "mdi:flower"},
                                                      *many])})
    model = build_model(snap, KnobSettings(), "de", room="living_room")
    found = build_values(snap, model, "living_room", "screen")["screen"]
    assert found["state"] == "off" and found["paused"] is False and found["views"] is False
    assert found["pausable"] is True
    assert len(found["screens"]) == MAX_SCREENS
    assert found["screens"][0] == {"id": "plants", "label": "Pflanzen", "icon": "mdi:flower"}
    assert found["screens"][1] == {"id": "s0", "label": "Screen 0", "icon": "mdi:image"}


def test_screen_values_text_flags_and_no_screen():
    # A template attribute can come back as text.
    snap = home(**{SCREEN: screen_state(paused="True", views="false", pausable="false")})
    found = build_values(snap, model_of(snap), "living_room", "screen")["screen"]
    assert (found["paused"], found["pausable"], found["views"]) == (True, False, False)
    # A screen without the attribute cannot be paused.
    snap = home(**{SCREEN: screen_state(pausable=None)})
    assert build_values(snap, model_of(snap), "living_room", "screen")["screen"]["pausable"] is False
    # No screen in the model: an unavailable screen, and nothing in the launcher.
    snap = home()
    assert build_values(snap, model_of(snap), "living_room", "screen")["screen"] == {
        "state": "unavailable", "paused": False, "pausable": False, "views": False, "screens": []}
    assert "screen" not in build_values(snap, model_of(snap), "living_room", "launcher")


# --- the events -----------------------------------------------------------------------------------


def calls(event, **screen_kw):
    snap = home(**{SCREEN: screen_state(**screen_kw)})
    return event_to_calls(event, model_of(snap), KnobSettings(), states=states_of(snap))


def test_screen_show_call():
    assert calls(ev("action", "screen:air")) == [
        ("script", "turn_on", {"entity_id": "script.frame_screen_show", "variables": {"screen": "air"}})]


def test_screen_show_unknown_id_calls_nothing():
    assert calls(ev("action", "screen:calendar")) == []
    assert calls(ev("action", "screen:")) == []
    assert calls(ev("action", "air")) == []
    # Another area's event calls nothing.
    assert calls(ev("action", "screen:air", area="hall")) == []


def test_screen_tap_pauses_or_resumes():
    assert calls(ev("tap", "play"), paused=False) == [("script", "turn_on", {"entity_id": "script.frame_pause"})]
    assert calls(ev("tap", "play"), paused=True) == [("script", "turn_on", {"entity_id": "script.frame_resume"})]
    assert calls(ev("tap", "next")) == []


def test_screen_tap_respects_pausable():
    # Takeover music (or no attribute): a running screen that cannot be paused calls nothing on a tap.
    assert calls(ev("tap", "play"), state="music", paused=False, pausable=False) == []
    assert calls(ev("tap", "play"), paused=False, pausable=None) == []
    # A paused screen can always resume.
    assert calls(ev("tap", "play"), paused=True, pausable=False) == [
        ("script", "turn_on", {"entity_id": "script.frame_resume"})]
    # Choosing a screen and stepping views do not depend on it.
    assert calls(ev("action", "screen:air"), state="music", pausable=False)[0][2]["entity_id"] == \
        "script.frame_screen_show"


def test_screen_swipe_steps_views():
    assert calls(ev("swipe", "left"), views=True) == [
        ("script", "turn_on", {"entity_id": "script.frame_view_step", "variables": {"step": 1}})]
    assert calls(ev("swipe", "right"), views=True) == [
        ("script", "turn_on", {"entity_id": "script.frame_view_step", "variables": {"step": -1}})]
    assert calls(ev("swipe", "left"), views=False) == []
    assert calls(ev("swipe", "up"), views=True) == []


@pytest.mark.parametrize("state", ["off", "controls", "calendar", "unavailable"])
def test_screen_events_call_nothing_outside_ambient(state):
    snap = home(**{SCREEN: screen_state()})
    model = model_of(snap)
    states = {**states_of(snap), SCREEN: EntityState(state, dict(snap.states[SCREEN].attributes))}
    for event in (ev("action", "screen:air"), ev("tap", "play"), ev("swipe", "left"), ev("swipe", "right")):
        assert event_to_calls(event, model, KnobSettings(), states=states) == [], (state, event)
    # A screen gone from Home Assistant, or no states given: nothing either.
    assert event_to_calls(ev("tap", "play"), model, KnobSettings(), states={}) == []
    assert event_to_calls(ev("tap", "play"), model, KnobSettings()) == []


def test_a_screen_with_its_own_views_is_driven_by_its_listed_ids():
    """A screen other than the Ramka (the media screen) rotates through ids of its own: a state it
    lists in `screens` is a running screen, so choosing, pausing and resuming call its scripts."""
    own = [{"id": "now_playing", "label": "Now playing", "icon": "mdi:music"},
           {"id": "lyrics", "label": "Lyrics", "icon": "mdi:book-open-variant"}]
    assert calls(ev("action", "screen:lyrics"), state="now_playing", listed=own) == [
        ("script", "turn_on", {"entity_id": "script.frame_screen_show", "variables": {"screen": "lyrics"}})]
    assert calls(ev("tap", "play"), state="lyrics", listed=own, paused=True) == [
        ("script", "turn_on", {"entity_id": "script.frame_resume"})]
    # A state it does not list (and none of the Ramka's) is still not a running screen.
    assert calls(ev("tap", "play"), state="standby", listed=own) == []


def test_screen_events_without_screen_in_model():
    snap = home()
    assert event_to_calls(ev("action", "screen:air"), model_of(snap), KnobSettings(), states=states_of(snap)) == []


def test_start_view_offers_app_screen():
    with_screen = model_of(home(**{SCREEN: screen_state()}))
    assert start_view_options(with_screen) == ["last", "launcher", "app:media", "app:light", "app:screen",
                                               "app:home"]
    assert "app:screen" not in start_view_options(model_of(home()))
    assert settings_from_options({"start_view": "app:screen"}).start_view == "app:screen"


# --- the coordinator ------------------------------------------------------------------------------


@pytest.fixture(autouse=False)
def custom(enable_custom_integrations):
    yield


def _ha_screen(hass, area, state="climate", **kw):
    attrs = screen_state(state, area=area, **kw)["attributes"]
    hass.states.async_set(SCREEN, state, attrs)


async def test_coordinator_screen_app(hass, custom):
    def before(hass, entry, device):
        _ha_screen(hass, device.area_id)

    ctx = await make_setup(hass, before=before)
    await go_online(ctx)
    model = ctx.knob.last("set_model")
    assert model["screen"] == {"entity": SCREEN, "label": "Frame"}
    assert model["apps"] == ["media", "light", "screen", "home"]
    select = hass.states.get("select.knob_one_screen")
    assert select.state == "auto" and select.attributes["options"] == ["auto", "none", SCREEN]
    assert "app:screen" in hass.states.get("select.knob_one_start_view").attributes["options"]

    # The knob shows the Screen app: a change on the screen is pushed.
    ctx.hass.bus.async_fire(EVENT_INPUT, {"device_id": ctx.device.id, "knob": "knob-one", "area": ctx.lounge.id,
                                          "view": "screen", "kind": "focus", "target": "", "value": "0"})
    await hass.async_block_till_done()
    assert ctx.knob.last("set_values")["screen"]["state"] == "climate"
    _ha_screen(hass, ctx.lounge.id, "air", paused=True)
    await later(hass)
    assert ctx.knob.last("set_values")["screen"] == {"state": "air", "paused": True, "pausable": True,
                                                    "views": False, "screens": LIST}

    # A tap calls the screen's script.
    called = []
    hass.services.async_register("script", "turn_on", lambda call: called.append(dict(call.data)))
    ctx.hass.bus.async_fire(EVENT_INPUT, {"device_id": ctx.device.id, "knob": "knob-one", "area": ctx.lounge.id,
                                          "view": "screen", "kind": "tap", "target": "play", "value": "0"})
    await hass.async_block_till_done()
    assert called == [{"entity_id": "script.frame_resume"}]

    # The screen goes unavailable: the app goes.
    ctx.knob.clear()
    hass.states.async_set(SCREEN, "unavailable", {})
    await later(hass)
    assert "screen" not in ctx.knob.last("set_model")["apps"]
    # ... and comes back.
    _ha_screen(hass, ctx.lounge.id)
    await later(hass)
    assert "screen" in ctx.knob.last("set_model")["apps"]

    # The select: none takes the app away at once.
    ctx.knob.clear()
    await hass.services.async_call("select", "select_option", {"entity_id": "select.knob_one_screen",
                                                               "option": "none"}, blocking=True)
    await hass.async_block_till_done()
    assert "screen" not in ctx.knob.last("set_model")["apps"]
    assert ctx.entry.options["screen"] == "none"


async def test_coordinator_finds_a_screen_that_appears(hass, custom):
    ctx = await make_setup(hass)
    await go_online(ctx)
    assert "screen" not in ctx.knob.last("set_model")["apps"]
    # As at a Home Assistant start: the template sensor is registered, its state comes later.
    er.async_get(hass).async_get_or_create("sensor", "template", "frame_screen", suggested_object_id="frame_screen")
    await later(hass)
    assert "screen" not in ctx.knob.last("set_model")["apps"]
    _ha_screen(hass, ctx.lounge.id)
    await later(hass)
    assert ctx.knob.last("set_model")["screen"]["entity"] == SCREEN
