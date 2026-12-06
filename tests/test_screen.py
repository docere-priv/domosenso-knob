"""The Screen app: the knob drives a screen that offers the screen contract (the Ramka's
`sensor.<prefix>_screen`, `screen_contract: 1`). Invented names only."""
import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.domosenso_knob.const import EVENT_INPUT, MAX_SCREENS
from custom_components.domosenso_knob.coordinator import (
    migrate_screen_option,
    read_start_view,
    settings_from_options,
    start_view_options,
)
from custom_components.domosenso_knob.dispatch import event_to_calls
from custom_components.domosenso_knob.model import (
    EntityState,
    KnobSettings,
    QuickAction,
    build_model,
    screen_apps,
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
                 listed=None, contract=1, pausable=True, component="ramka"):
    attrs = {"component": component, "label": label, "area": area, "screens": LIST if listed is None else listed,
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
    assert screens(snap)[0] == {"entity": SCREEN, "label": "Frame", "area": "living_room", "component": "ramka"}


@pytest.mark.parametrize(("contract", "found"), [
    (1, True), ("1", True), (" 1 ", True), (2, False), ("2", False), ("x", False), ("", False),
    (True, False), (None, False), ("1.5", False)])
def test_contract_may_arrive_as_text(contract, found):
    # A template sensor's attributes can come rendered as text: "1" is contract 1.
    snap = home(**{SCREEN: screen_state(contract=contract)})
    assert bool(screens(snap)) is found
    model = model_of(snap)
    assert ("screen" in model["apps"]) is found


def test_screen_apps_order_room_first_then_label():
    """Amendment 26: every found screen is an app, the knob's room's first, then by label."""
    snap = home(**{OTHER: screen_state(area="hall", label="Hall frame"), SCREEN: screen_state(),
                   "sensor.bar_screen": screen_state(area=None, label="Bar", component="media-screen")})
    assert [s["entity"] for s in screen_apps(snap, KnobSettings(), "living_room")] == [
        SCREEN, "sensor.bar_screen", OTHER]
    assert [s["entity"] for s in screen_apps(snap, KnobSettings(), "hall")] == [OTHER, "sensor.bar_screen", SCREEN]
    # Switched off: not an app.
    off = KnobSettings(screens_off=(SCREEN,))
    assert [s["entity"] for s in screen_apps(snap, off, "living_room")] == ["sensor.bar_screen", OTHER]
    assert screen_apps(home(), KnobSettings(), "living_room") == []


def test_screen_app_tints():
    """The Ramka purple, the media screen pink, another teal; a second of a kind the next free one."""
    snap = home(**{SCREEN: screen_state(), "sensor.bar_screen": screen_state(label="Bar", component="media-screen"),
                   "sensor.tv_screen": screen_state(label="TV", component="other")})
    tints = {s["entity"]: s["tint"] for s in screen_apps(snap, KnobSettings(), "living_room")}
    assert tints == {SCREEN: "purple", "sensor.bar_screen": "pink", "sensor.tv_screen": "teal"}
    # Two Ramkas: the first by order keeps purple, the second takes pink, the media screen then teal.
    snap = home(**{SCREEN: screen_state(label="A"), OTHER: screen_state(label="B"),
                   "sensor.bar_screen": screen_state(label="C", component="media-screen")})
    tints = [s["tint"] for s in screen_apps(snap, KnobSettings(), "living_room")]
    assert tints == ["purple", "pink", "teal"]
    # No component: teal.
    snap = home(**{SCREEN: screen_state(component=None)})
    assert screen_apps(snap, KnobSettings(), "living_room")[0]["tint"] == "teal"


def test_settings_read_screens_off():
    assert settings_from_options({}).screens_off == ()
    assert settings_from_options({"screens_off": [SCREEN, SCREEN, "light.x", 3]}).screens_off == (SCREEN,)
    assert settings_from_options({"screens_off": "x"}).screens_off == ()
    # The old option alone no longer chooses anything (it is migrated at setup).
    assert settings_from_options({"screen": "none"}).screens_off == ()


@pytest.mark.parametrize(("old", "off"), [
    ("auto", []), ("none", [SCREEN, OTHER]), (SCREEN, [OTHER]), (OTHER, [SCREEN]), (3, [])])
def test_migrate_the_screen_option(old, off):
    options = migrate_screen_option({"screen": old, "dim_after": 30}, {SCREEN, OTHER})
    assert options == {"dim_after": 30, "screens_off": off}
    assert migrate_screen_option({"dim_after": 30}, {SCREEN}) is None


# --- the model ------------------------------------------------------------------------------------


def test_model_has_screen_apps_before_home():
    model = model_of(home(**{SCREEN: screen_state()}), KnobSettings(actions=()))
    assert model["screens"] == [{"entity": SCREEN, "label": "Frame", "tint": "purple"}]
    # Amendment 24's one screen, for one version.
    assert model["screen"] == {"entity": SCREEN, "label": "Frame"}
    assert model["apps"] == ["media", "light", "screen", "home"]
    tv = QuickAction("script.tv_on", "TV", None, False, "living_room")
    model = model_of(home(**{SCREEN: screen_state()}), KnobSettings(actions=(tv,)))
    assert model["apps"] == ["shortcuts", "media", "light", "screen", "home"]
    assert list(model)[-3:] == ["screens", "screen", "home"]
    # An unavailable sensor: no screen, no app.
    gone = model_of(home(**{SCREEN: st("unavailable")}))
    assert "screens" not in gone and "screen" not in gone and "screen" not in gone["apps"]
    assert "screens" not in model_of(home(**{SCREEN: screen_state()}), KnobSettings(screens_off=(SCREEN,)))
    # A knob without a room: Home only.
    assert "screens" not in build_model(home(**{SCREEN: screen_state()}), KnobSettings(), "en", room=None)


def test_model_two_screens_and_the_limit():
    snap = home(**{SCREEN: screen_state(), "sensor.bar_screen": screen_state(area=None, label="Bar",
                                                                           component="media-screen")})
    model = model_of(snap)
    assert model["screens"] == [{"entity": SCREEN, "label": "Frame", "tint": "purple"},
                                {"entity": "sensor.bar_screen", "label": "Bar", "tint": "pink"}]
    assert model["screen"]["entity"] == SCREEN
    four = {f"sensor.s{i}_screen": screen_state(label=f"S{i}") for i in range(4)}
    assert [s["label"] for s in model_of(home(**four))["screens"]] == ["S0", "S1", "S2"]


def test_model_screen_label_falls_back():
    snap = home(**{SCREEN: screen_state(label=None)})
    assert model_of(snap)["screens"][0]["label"] == SCREEN
    snap = home(**{SCREEN: screen_state(label="x" * 60)})
    assert model_of(snap)["screens"][0]["label"] == "x" * 48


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
    assert values == {"area": "living_room", "view": "screen", "screens": [{
        "entity": SCREEN, "state": "air", "paused": True, "pausable": True, "views": True, "pages": LIST}],
        "screen": {"state": "air", "paused": True, "pausable": True, "views": True, "screens": LIST}}
    # The launcher carries it too (its Screen previews).
    launcher = build_values(snap, model, "living_room", "launcher")
    assert launcher["screens"] == values["screens"] and launcher["screen"] == values["screen"]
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
    assert build_values(snap, model_of(snap), "living_room", "screen")["screens"] == []
    assert "screens" not in build_values(snap, model_of(snap), "living_room", "launcher")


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


def test_start_view_offers_each_screen():
    two = model_of(home(**{SCREEN: screen_state(), OTHER: screen_state(area="hall", label="Hall")}))
    assert start_view_options(two) == ["last", "launcher", "app:media", "app:light", f"app:screen:{SCREEN}",
                                       f"app:screen:{OTHER}", "app:home"]
    assert not any(o.startswith("app:screen") for o in start_view_options(model_of(home())))
    # Amendment 24's value is still read (the first screen); a screen's is kept, anything else is last.
    assert settings_from_options({"start_view": "app:screen"}).start_view == "app:screen"
    assert read_start_view(f"app:screen:{SCREEN}") == f"app:screen:{SCREEN}"
    assert read_start_view("app:screen:light.x") == "last"
    assert read_start_view("app:screen:sensor.x") == "last"


# --- the coordinator ------------------------------------------------------------------------------


@pytest.fixture(autouse=False)
def custom(enable_custom_integrations):
    yield


def _ha_screen(hass, area, state="climate", **kw):
    attrs = screen_state(state, area=area, **kw)["attributes"]
    hass.states.async_set(SCREEN, state, attrs)


async def test_coordinator_screen_apps(hass, custom):
    def before(hass, entry, device):
        _ha_screen(hass, device.area_id)

    ctx = await make_setup(hass, before=before)
    await go_online(ctx)
    model = ctx.knob.last("set_model")
    assert model["screens"] == [{"entity": SCREEN, "label": "Frame", "tint": "purple"}]
    assert model["apps"] == ["media", "light", "screen", "home"]
    # A switch per screen, on by default; the Screen select is gone.
    switch = hass.states.get("switch.knob_one_screen_frame")
    assert switch.state == "on" and switch.attributes["screen"] == SCREEN
    assert switch.attributes["tint"] == "purple"
    assert switch.attributes["friendly_name"].endswith("Screen Frame")
    assert hass.states.get("select.knob_one_screen") is None
    assert f"app:screen:{SCREEN}" in hass.states.get("select.knob_one_start_view").attributes["options"]

    # The knob shows a Screen app: a change on the screen is pushed.
    ctx.hass.bus.async_fire(EVENT_INPUT, {"device_id": ctx.device.id, "knob": "knob-one", "area": ctx.lounge.id,
                                          "view": "screen", "kind": "focus", "target": "", "value": "0"})
    await hass.async_block_till_done()
    assert ctx.knob.last("set_values")["screens"][0]["state"] == "climate"
    _ha_screen(hass, ctx.lounge.id, "air", paused=True)
    await later(hass)
    assert ctx.knob.last("set_values")["screens"] == [{"entity": SCREEN, "state": "air", "paused": True,
                                                       "pausable": True, "views": False, "pages": LIST}]

    # A tap names its screen.
    called = []
    hass.services.async_register("script", "turn_on", lambda call: called.append(dict(call.data)))
    ctx.hass.bus.async_fire(EVENT_INPUT, {"device_id": ctx.device.id, "knob": "knob-one", "area": ctx.lounge.id,
                                          "view": "screen", "kind": "tap", "target": f"play@{SCREEN}", "value": "0"})
    await hass.async_block_till_done()
    assert called == [{"entity_id": "script.frame_resume"}]

    # The screen goes unavailable: the app goes, the switch stays, unavailable.
    ctx.knob.clear()
    hass.states.async_set(SCREEN, "unavailable", {})
    await later(hass)
    assert "screen" not in ctx.knob.last("set_model")["apps"]
    assert hass.states.get("switch.knob_one_screen_frame").state == "unavailable"
    # ... and comes back.
    _ha_screen(hass, ctx.lounge.id)
    await later(hass)
    assert "screen" in ctx.knob.last("set_model")["apps"]

    # The switch off takes the app away at once, and is stored.
    ctx.knob.clear()
    await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.knob_one_screen_frame"}, blocking=True)
    await hass.async_block_till_done()
    assert "screen" not in ctx.knob.last("set_model")["apps"]
    assert ctx.entry.options["screens_off"] == [SCREEN]
    assert hass.states.get("switch.knob_one_screen_frame").state == "off"
    assert hass.states.get("switch.knob_one_screen_frame").attributes["tint"] is None
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.knob_one_screen_frame"}, blocking=True)
    await hass.async_block_till_done()
    assert "screen" in ctx.knob.last("set_model")["apps"]
    assert ctx.entry.options["screens_off"] == []


async def test_coordinator_two_screens_by_target(hass, custom):
    bar = "sensor.bar_screen"

    def before(hass, entry, device):
        _ha_screen(hass, device.area_id)
        hass.states.async_set(bar, "now_playing", screen_state(
            "now_playing", area=None, label="Bar", component="media-screen",
            listed=[{"id": "now_playing", "label": "Now playing", "icon": "mdi:music"},
                    {"id": "lyrics", "label": "Lyrics", "icon": "mdi:image"}])["attributes"])

    ctx = await make_setup(hass, before=before)
    await go_online(ctx)
    assert [(s["entity"], s["tint"]) for s in ctx.knob.last("set_model")["screens"]] == [
        (SCREEN, "purple"), (bar, "pink")]
    assert hass.states.get("switch.knob_one_screen_bar").state == "on"
    called = []
    hass.services.async_register("script", "turn_on", lambda call: called.append(dict(call.data)))
    for target in (f"screen:lyrics@{bar}", "screen:air", f"screen:air@{SCREEN}", "screen:air@sensor.nope_screen"):
        ctx.hass.bus.async_fire(EVENT_INPUT, {"device_id": ctx.device.id, "knob": "knob-one", "area": ctx.lounge.id,
                                              "view": "screen", "kind": "action", "target": target, "value": "0"})
        await hass.async_block_till_done()
    assert called == [
        {"entity_id": "script.bar_screen_show", "variables": {"screen": "lyrics"}},
        {"entity_id": "script.frame_screen_show", "variables": {"screen": "air"}},  # no suffix: the first
        {"entity_id": "script.frame_screen_show", "variables": {"screen": "air"}}]


async def test_coordinator_migrates_the_screen_select(hass, custom):
    """Amendment 24's select chose one screen: the others are switched off, once, and it is removed."""
    bar = "sensor.bar_screen"

    def before(hass, entry, device):
        _ha_screen(hass, device.area_id)
        hass.states.async_set(bar, "climate", screen_state(label="Bar", component="media-screen")["attributes"])
        hass.config_entries.async_update_entry(entry, options={**entry.options, "screen": bar})
        er.async_get(hass).async_get_or_create("select", "domosenso_knob", f"{entry.data['device_id']}_screen",
                                               suggested_object_id="knob_one_screen", config_entry=entry)

    ctx = await make_setup(hass, before=before)
    await go_online(ctx)
    assert "screen" not in ctx.entry.options and ctx.entry.options["screens_off"] == [SCREEN]
    assert [s["entity"] for s in ctx.knob.last("set_model")["screens"]] == [bar]
    assert hass.states.get("switch.knob_one_screen_frame").state == "off"
    assert er.async_get(hass).async_get("select.knob_one_screen") is None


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
    assert ctx.knob.last("set_model")["screens"][0]["entity"] == SCREEN
    # Its switch appears with it.
    assert hass.states.get("switch.knob_one_screen_frame").state == "on"
