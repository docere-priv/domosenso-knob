"""Iteration 3a, Light: the room's light and its zones as targets, a Hue-remote-like on (the target's
smart scene, or the store's override), scenes per target. Invented names only."""
import pytest

from custom_components.domosenso_knob.const import MAX_MODEL_BYTES, MAX_SCENES, MAX_TARGETS
from custom_components.domosenso_knob.dispatch import event_to_calls
from custom_components.domosenso_knob.model import (
    EntityState, KnobSettings, build_model, group_scenes, model_bytes, smart_scene, snapshot_from_dict)
from custom_components.domosenso_knob.store import AREA_DEFAULTS, merge, normalize, resolve
from custom_components.domosenso_knob.values import build_values

SETTINGS = KnobSettings()
ROOM_DEVICE, ZONE_DEVICE = "dev-den", "dev-sofa"


def st(state, **attrs):
    return {"state": str(state), "attributes": attrs}


def hue_scene(group, kind="room", **extra):
    """An ordinary Hue scene: the static attributes (brightness, speed, is_dynamic) besides the group."""
    return {"group_name": group, "group_type": kind, "name": extra.pop("name", "Read"), "speed": 0.5,
            "brightness": 200, "is_dynamic": False, **extra}


def smart(group, kind="room"):
    """A Hue smart scene (time of day): the group, its name and is_active only."""
    return {"group_name": group, "group_type": kind, "name": "Daylight", "is_active": False}


def raw(zones=(), on_scenes=None, **extra_states):
    """Den: a Hue room group (light.den) with two scenes and a smart scene on its device; Sofa, a
    Hue zone (light.sofa) with a scene and a smart scene; Desk, a plain light (no Hue group)."""
    area = {}
    if zones:
        area["zones"] = list(zones)
    if on_scenes is not None:
        area["on_scenes"] = on_scenes
    states = {
        "light.den": st("on", brightness=128, is_hue_group=True, hue_type="room", friendly_name="Den",
                        entity_id=["light.den_a", "light.den_b"]),
        "light.den_a": st("on", brightness=100),
        "light.den_b": st("on", brightness=150),
        "light.sofa": st("off", is_hue_group=True, hue_type="zone", friendly_name="Sofa corner"),
        "light.desk": st("on", brightness=255, friendly_name="Desk lamp"),
        "scene.den_read": st("2026-11-29T10:00:00+00:00", friendly_name="Den Read", **hue_scene("Den")),
        "scene.den_relax": st("2026-11-29T11:00:00+00:00", friendly_name="Den Relax",
                              **hue_scene("Den", name="Relax")),
        "scene.den_daylight": st("unknown", friendly_name="Den Daylight", **smart("Den")),
        "scene.sofa_film": st("2026-11-29T09:00:00+00:00", friendly_name="Sofa Film",
                              **hue_scene("Sofa corner", "zone", name="Film")),
        "scene.sofa_daylight": st("unknown", friendly_name="Sofa Daylight", **smart("Sofa corner", "zone")),
    }
    for key, value in extra_states.items():
        states[key.replace("__", ".")] = value
    return {
        "areas": [{"id": "den", "name": "Den"}],
        "entities_by_area": {"den": ["light.den", "light.den_a", "light.den_b", "scene.den_read",
                                     "scene.den_relax", "scene.den_daylight"]},
        "entity_devices": {"light.den": ROOM_DEVICE, "scene.den_read": ROOM_DEVICE, "scene.den_relax": ROOM_DEVICE,
                           "scene.den_daylight": ROOM_DEVICE, "light.sofa": ZONE_DEVICE,
                           "scene.sofa_film": ZONE_DEVICE, "scene.sofa_daylight": ZONE_DEVICE},
        "states": states,
        "rooms": [],
        "settings": {"areas": {"den": area}} if area else None,
    }


def snap(**kw):
    return snapshot_from_dict(raw(**kw))


def model_of(snapshot):
    return build_model(snapshot, SETTINGS, "en", room="den")


# --- the model ------------------------------------------------------------------------------------


def test_model_targets_room_first_then_zones_in_order():
    model = model_of(snap(zones=["light.sofa", "light.desk"]))
    targets = model["light"]["targets"]
    assert [t["entity"] for t in targets] == ["light.den", "light.sofa", "light.desk"]
    # The room's light is named by the room; a zone by its own name.
    assert [t["label"] for t in targets] == ["Den", "Sofa corner", "Desk lamp"]
    assert set(targets[0]) == {"entity", "label", "scenes", "on_scene"}
    assert [s["id"] for s in targets[0]["scenes"]] == ["scene.den_read", "scene.den_relax", "scene.den_daylight"]
    # A zone's scenes: those of its Hue group (on its device).
    assert targets[1]["scenes"] == [{"id": "scene.sofa_film", "label": "Sofa Film"},
                                    {"id": "scene.sofa_daylight", "label": "Sofa Daylight"}]
    assert targets[2]["scenes"] == [] and targets[2]["on_scene"] is None
    assert model["apps"] == ["light", "home"]


def test_model_without_zones_has_the_room_only():
    assert [t["entity"] for t in model_of(snap())["light"]["targets"]] == ["light.den"]


def test_model_skips_gone_and_repeated_zones():
    model = model_of(snap(zones=["light.gone", "light.den", "light.sofa", "light.sofa"]))
    assert [t["entity"] for t in model["light"]["targets"]] == ["light.den", "light.sofa"]


def test_model_caps_the_targets():
    lamps = {f"light__z{i}": st("off", friendly_name=f"Zone {i}") for i in range(10)}
    model = model_of(snap(zones=[f"light.z{i}" for i in range(10)], **lamps))
    assert len(model["light"]["targets"]) == MAX_TARGETS == 6
    assert model["light"]["targets"][0]["entity"] == "light.den"


def test_model_caps_scenes_per_target():
    scenes = {f"scene__sofa_{i}": st("unknown", friendly_name=f"S{i}", **hue_scene("Sofa corner", "zone"))
              for i in range(30)}
    model = model_of(snap(zones=["light.sofa"], **scenes))
    assert len(model["light"]["targets"][1]["scenes"]) == MAX_SCENES


def test_fit_model_cuts_scenes_across_targets():
    long = "x" * 700  # scene ids travel whole: 48 of them do not fit
    scenes = {}
    for zone in ("a", "b"):
        scenes[f"light__{zone}"] = st("off", friendly_name=f"Zone {zone}", is_hue_group=True, hue_type="zone")
        for i in range(24):
            scenes[f"scene__{zone}_{long}_{i}"] = st("unknown", friendly_name=f"Scene {i}",
                                                     **hue_scene(f"Zone {zone}", "zone"))
    model = model_of(snap(zones=["light.a", "light.b"], **scenes))
    assert model_bytes(model) <= MAX_MODEL_BYTES
    counts = [len(t["scenes"]) for t in model["light"]["targets"]]
    # Cut from the target with the most scenes first: both zones keep about as many.
    assert counts[1] < 24 and counts[2] < 24 and abs(counts[1] - counts[2]) <= 1


# --- the smart scene ------------------------------------------------------------------------------


def test_smart_scene_is_the_one_without_static_attributes_on_the_group():
    s = snap(zones=["light.sofa"])
    assert smart_scene(s, "light.den") == "scene.den_daylight"
    assert smart_scene(s, "light.sofa") == "scene.sofa_daylight"
    targets = model_of(s)["light"]["targets"]
    assert [t["on_scene"] for t in targets] == ["scene.den_daylight", "scene.sofa_daylight"]


def test_smart_scene_by_group_name_without_devices():
    data = raw()
    data["entity_devices"] = {}
    s = snapshot_from_dict(data)
    assert smart_scene(s, "light.den") == "scene.den_daylight"
    assert group_scenes(s, "light.den") == ["scene.den_read", "scene.den_relax", "scene.den_daylight"]
    # A zone group of the same name is not the room.
    data["states"]["light.den"]["attributes"]["hue_type"] = "zone"
    assert smart_scene(snapshot_from_dict(data), "light.den") is None


def test_smart_scene_needs_is_active():
    # Without the static attributes but without is_active either: not a smart scene.
    s = snap(scene__den_daylight=st("unknown", group_name="Den", group_type="room", name="Daylight"))
    assert smart_scene(s, "light.den") is None


def test_no_smart_scene():
    data = raw()
    del data["states"]["scene.den_daylight"]
    assert smart_scene(snapshot_from_dict(data), "light.den") is None
    assert model_of(snapshot_from_dict(data))["light"]["targets"][0]["on_scene"] is None
    # A plain light has none, even named as a Hue group.
    assert smart_scene(snap(), "light.desk") is None


def test_on_scene_override_and_its_fallback():
    model = model_of(snap(zones=["light.sofa"], on_scenes={"light.den": "scene.den_relax"}))
    assert [t["on_scene"] for t in model["light"]["targets"]] == ["scene.den_relax", "scene.sofa_daylight"]
    gone = model_of(snap(on_scenes={"light.den": "scene.gone"}))
    assert gone["light"]["targets"][0]["on_scene"] == "scene.den_daylight"


# --- the values -----------------------------------------------------------------------------------


def test_values_per_target_in_the_model_order():
    s = snap(zones=["light.sofa", "light.desk"])
    model = model_of(s)
    values = build_values(s, model, "den", "light")
    assert values["light"] == {"targets": [
        {"on": True, "brightness": 50, "scene": "scene.den_relax"},  # the scene activated last
        {"on": False, "brightness": 0, "scene": None},
        {"on": True, "brightness": 100, "scene": None},
    ]}
    launcher = build_values(s, model, "den", "launcher")
    assert launcher["light"] == values["light"]
    assert launcher["summary"]["light"] == {"on": True, "brightness": 50}


def test_scenes_view_is_gone():
    s = snap()
    assert "light" not in build_values(s, model_of(s), "den", "scenes")


# --- the events -----------------------------------------------------------------------------------


def ev(kind, target="", value="0"):
    return {"area": "den", "view": "light", "kind": kind, "target": target, "value": value}


def calls(event, snapshot):
    return event_to_calls(event, model_of(snapshot), SETTINGS, states=snapshot.states)


def test_toggle_on_turns_off():
    assert calls(ev("tap", "toggle:light.den"), snap()) == [("light", "turn_off", {"entity_id": "light.den"})]


def test_toggle_off_activates_the_smart_scene():
    s = snap(zones=["light.sofa"])
    assert calls(ev("tap", "toggle:light.sofa"), s) == [("scene", "turn_on", {"entity_id": "scene.sofa_daylight"})]


def test_toggle_off_activates_the_override():
    s = snap(zones=["light.sofa"], on_scenes={"light.sofa": "scene.sofa_film"})
    assert calls(ev("tap", "toggle:light.sofa"), s) == [("scene", "turn_on", {"entity_id": "scene.sofa_film"})]


def test_toggle_off_without_a_smart_scene_turns_on_without_brightness():
    s = snap(zones=["light.desk"], light__desk=st("off", friendly_name="Desk lamp"))
    assert calls(ev("tap", "toggle:light.desk"), s) == [("light", "turn_on", {"entity_id": "light.desk"})]


def test_toggle_off_with_an_unavailable_smart_scene_turns_on():
    s = snap(zones=["light.sofa"], scene__sofa_daylight=st("unavailable", **smart("Sofa corner", "zone")))
    assert calls(ev("tap", "toggle:light.sofa"), s) == [("light", "turn_on", {"entity_id": "light.sofa"})]


def test_turn_a_zone_sets_its_brightness():
    s = snap(zones=["light.sofa"])
    assert calls(ev("turn", "light.sofa", "40"), s) == [
        ("light", "turn_on", {"entity_id": "light.sofa", "brightness_pct": 40})]
    assert calls(ev("turn", "light.sofa", "0"), s) == [("light", "turn_off", {"entity_id": "light.sofa"})]


def test_turn_the_room_keeps_group_dimming():
    # light.den is on at 50 %, its members at 39 % and 59 %: +10 each.
    assert calls(ev("turn", "light.den", "60"), snap()) == [
        ("light", "turn_on", {"entity_id": "light.den_a", "brightness_pct": 49}),
        ("light", "turn_on", {"entity_id": "light.den_b", "brightness_pct": 69})]


def test_action_a_scene_of_a_zone():
    s = snap(zones=["light.sofa"])
    assert calls({**ev("action", "scene.sofa_film")}, s) == [("scene", "turn_on", {"entity_id": "scene.sofa_film"})]
    # Not offered: nothing.
    assert calls({**ev("action", "scene.elsewhere")}, s) == []


@pytest.mark.parametrize("event", [ev("tap", "toggle:light.sofa"), ev("turn", "light.sofa", "30")])
def test_unavailable_target_calls_nothing(event):
    s = snap(zones=["light.sofa"], light__sofa=st("unavailable"))
    assert calls(event, s) == []


@pytest.mark.parametrize("event", [ev("tap", "toggle:light.other"), ev("turn", "light.other", "30"),
                                   ev("tap", "toggle"), ev("turn", "", "30")])
def test_unknown_target_calls_nothing(event):
    assert calls(event, snap(light__other=st("on"))) == []


# --- the store ------------------------------------------------------------------------------------


def test_store_defaults_zones_and_on_scenes():
    assert AREA_DEFAULTS["zones"] == [] and AREA_DEFAULTS["on_scenes"] == {}
    assert normalize({"areas": {"den": {}}})["areas"]["den"]["zones"] == []


def test_store_merges_zones_and_on_scenes():
    data = merge(normalize({}), {"areas": {"den": {"zones": ["light.sofa", "light.sofa", "light.desk"],
                                                    "on_scenes": {"light.den": "scene.den_relax"}}}})
    assert data["areas"]["den"]["zones"] == ["light.sofa", "light.desk"]
    data = merge(data, {"areas": {"den": {"on_scenes": {"light.sofa": "scene.sofa_film"}}}})
    assert data["areas"]["den"]["on_scenes"] == {"light.den": "scene.den_relax", "light.sofa": "scene.sofa_film"}
    data = merge(data, {"areas": {"den": {"on_scenes": {"light.den": None}, "zones": ["light.desk"]}}})
    assert data["areas"]["den"]["on_scenes"] == {"light.sofa": "scene.sofa_film"}
    assert data["areas"]["den"]["zones"] == ["light.desk"]
    data = merge(data, {"areas": {"den": {"on_scenes": None, "zones": None}}})
    assert data["areas"]["den"]["on_scenes"] == {} and data["areas"]["den"]["zones"] == []


@pytest.mark.parametrize("patch", [{"zones": ["scene.x"]}, {"zones": "light.x"},
                                   {"on_scenes": {"light.x": "script.y"}}, {"on_scenes": {"scene.x": "scene.y"}},
                                   {"on_scenes": ["scene.y"]}])
def test_store_refuses_bad_zones_and_on_scenes(patch):
    with pytest.raises(ValueError):
        merge(normalize({}), {"areas": {"den": patch}})


def test_resolve_drops_gone_zones_and_on_scenes():
    data = merge(normalize({}), {"areas": {"den": {"zones": ["light.gone", "light.sofa"],
                                                    "on_scenes": {"light.sofa": "scene.gone",
                                                                  "light.den": "scene.den_relax"}}}})
    notes = []
    view = resolve(data, lambda e: "gone" not in e, set(), notes.append)
    assert view["areas"]["den"]["zones"] == ["light.sofa"]
    assert view["areas"]["den"]["on_scenes"] == {"light.den": "scene.den_relax"}
    assert any("light.gone" in n for n in notes) and any("scene.gone" in n for n in notes)
    # The store keeps the owner's choice.
    assert data["areas"]["den"]["zones"] == ["light.gone", "light.sofa"]

