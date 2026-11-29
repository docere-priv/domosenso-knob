from dataclasses import replace
from datetime import UTC, datetime

from custom_components.domosenso_knob.model import EntityState, KnobSettings, build_model
from custom_components.domosenso_knob.values import build_values


def values(home, area, view, room="living_room", now=None, **states):
    """The values of `area`'s `view` on a knob in `room`."""
    snap = replace(home, states={**home.states, **{k: EntityState(*v) for k, v in states.items()}})
    return build_values(snap, build_model(snap, KnobSettings(), "en", room=room), area, view, now=now)


def test_values_media_playing(home):
    v = values(home, "living_room", "media")
    assert v == {"area": "living_room", "view": "media", "media": {
        "state": "playing", "title": "Paper Lanterns", "artist": "The Quiet Orchard",
        "source": "Streaming", "volume": 34}}


def test_values_player_off(home):
    v = values(home, "living_room", "media",
               **{"media_player.living_room_speaker": ("off", {"volume_level": 0.34, "friendly_name": "x",
                                                              "media_title": "stale"})})
    m = v["media"]
    assert m["state"] == "off"
    assert "title" not in m and "artist" not in m
    assert m["volume"] == 34


def test_values_player_off_without_volume(home):
    v = values(home, "living_room", "media", **{"media_player.living_room_speaker": ("off", {})})
    assert "volume" not in v["media"]


def test_values_player_unavailable(home):
    m = values(home, "living_room", "media",
               **{"media_player.living_room_speaker": ("unavailable", {})})["media"]
    assert m == {"state": "unavailable"}


def test_values_volume_clamped(home):
    m = values(home, "living_room", "media",
               **{"media_player.living_room_speaker": ("playing", {"volume_level": 1.4})})["media"]
    assert m["volume"] == 100


def test_values_light_on(home):
    v = values(home, "living_room", "light")
    assert v["light"] == {"targets": [{"on": True, "brightness": 67,  # 171 / 255
                                       "scene": "scene.living_room_relax"}]}
    assert "media" not in v


def test_values_light_off(home):
    light = values(home, "office", "light", room="office")["light"]["targets"][0]
    assert light["on"] is False
    assert light["brightness"] == 0


def test_values_light_on_without_brightness_attr(home):
    light = values(home, "living_room", "light",
                   **{"light.living_room": ("on", {})})["light"]["targets"][0]
    assert light["on"] is True and light["brightness"] == 100


def test_values_overview_playing(home):
    v = values(home, "_home", "overview")
    # The player is named by its room (the model's area label), not by its entity's name.
    assert v["overview"]["playing"] == "Living room · playing"
    # The room and the state apart, for the knob to translate the state (strings["playing"]).
    assert (v["overview"]["player"], v["overview"]["player_state"]) == ("Living room", "playing")
    assert v["overview"]["title"] == "Paper Lanterns"
    assert set(v) == {"area", "view", "overview"}


def test_values_overview_first_player_when_none_playing(home):
    v = values(home, "_home", "overview",
               **{"media_player.living_room_speaker": ("paused", {"friendly_name": "Virtual audio",
                                                                 "media_title": "Song B"})})
    assert v["overview"]["playing"] == "Living room · paused"
    assert v["overview"]["player_state"] == "paused" and v["overview"]["title"] == "Song B"


def test_values_overview_idle_player_has_no_title(home):
    o = values(home, "_home", "overview",
               **{"media_player.living_room_speaker": ("idle", {"friendly_name": "Virtual audio",
                                                               "media_title": "stale"}),
                  "media_player.bedroom_speaker": ("idle", {})})["overview"]
    assert (o["player"], o["player_state"]) == ("Living room", "idle")
    assert "title" not in o


def test_values_overview_sensors(home):
    rooms = (dict(home.rooms[0], climate={"temperature": "sensor.t"},
                  air={"co2": "sensor.c", "score": "sensor.a"}),) + home.rooms[1:]
    snap = replace(home, rooms=rooms, states={**home.states,
        "sensor.t": EntityState("21.5", {}), "sensor.c": EntityState("700", {}),
        "sensor.a": EntityState("unavailable", {})})
    v = build_values(snap, build_model(snap, KnobSettings(), "en", room="living_room"), "_home", "overview")
    assert v["overview"]["temp"] == 21.5
    assert v["overview"]["co2"] == 700
    assert v["overview"]["aq"] is None


def test_values_overview_without_sensors(home):
    o = values(home, "_home", "overview")["overview"]
    assert (o["temp"], o["co2"], o["aq"]) == (None, None, None)


def test_values_room_views_only_for_the_room(home):
    # Media and Light are the knob's room's own: another area's media or light view shows nothing.
    assert values(home, "bedroom", "media")["media"] == {"state": "unavailable"}
    assert values(home, "office", "light")["light"] == {"targets": []}


def test_values_overview_names_home_rooms_player(home):
    # The knob in the office (no player): the overview still names the living room's.
    o = values(home, "_home", "overview", room="office")["overview"]
    assert (o["player"], o["player_state"]) == ("Living room", "playing")


def test_values_now_playing_equals_media(home):
    media = values(home, "living_room", "media")
    now = values(home, "living_room", "now_playing")
    assert now["view"] == "now_playing"
    assert now["media"] == media["media"] and now["area"] == media["area"]


def test_values_scenes_view_is_gone(home):
    # Scenes open from the Light page's scene line now: no Scenes subpage, no values of its own.
    assert "light" not in values(home, "living_room", "scenes")


def test_launcher_values_include_overview(home):
    launcher = values(home, "living_room", "launcher")
    overview = values(home, "_home", "overview")
    assert launcher["overview"] == overview["overview"]


def test_values_air_equals_climate(home):
    """`air`, the Room app's second subpage (Air quality), is answered with the climate values."""
    rooms = (dict(home.rooms[0], climate={"temperature": "sensor.t"}, air={"co2": "sensor.c"}),) + home.rooms[1:]
    snap = replace(home, rooms=rooms, states={**home.states,
        "sensor.t": EntityState("21.5", {}), "sensor.c": EntityState("900", {})})
    model = build_model(snap, KnobSettings(), "en", room="living_room")
    air = build_values(snap, model, "living_room", "air")
    climate = build_values(snap, model, "living_room", "climate")
    assert air == {**climate, "view": "air"}
    assert air["climate"]["co2"] == 900 and air["climate"]["temp"] == 21.5


SPEAKER = "media_player.living_room_speaker"
TRACK = {"friendly_name": "x", "media_title": "Song", "media_duration": 240.4, "media_position": 60,
         "media_position_updated_at": "2026-11-29T18:00:00+00:00"}
AT = datetime(2026, 11, 29, 18, 0, 30, tzinfo=UTC)


def test_now_playing_progress_moves_on_while_playing(home):
    m = values(home, "living_room", "now_playing", now=AT, **{SPEAKER: ("playing", TRACK)})["media"]
    assert (m["position"], m["duration"]) == (90, 240)


def test_now_playing_progress_stands_while_paused(home):
    m = values(home, "living_room", "now_playing", now=AT, **{SPEAKER: ("paused", TRACK)})["media"]
    assert (m["position"], m["duration"]) == (60, 240)


def test_now_playing_progress_capped_at_the_duration(home):
    late = datetime(2026, 11, 29, 19, 0, 0, tzinfo=UTC)
    m = values(home, "living_room", "now_playing", now=late, **{SPEAKER: ("playing", TRACK)})["media"]
    assert m["position"] == 240


def test_no_progress_without_a_duration_or_off_now_playing(home):
    stream = {k: v for k, v in TRACK.items() if k != "media_duration"}
    assert "position" not in values(home, "living_room", "now_playing", now=AT, **{SPEAKER: ("playing", stream)})["media"]
    assert "position" not in values(home, "living_room", "now_playing", now=AT, **{SPEAKER: ("idle", TRACK)})["media"]
    # Controls and Sound carry no progress: their pushes stay equal while a track plays.
    assert "position" not in values(home, "living_room", "media", now=AT, **{SPEAKER: ("playing", TRACK)})["media"]
