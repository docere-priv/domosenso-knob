"""The room's sound level: the model's `sound`, the `sound` view's values, the rolling 15-minute
window and its pushes. Invented names only."""
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.domosenso_knob import coordinator as coordinator_module
from custom_components.domosenso_knob.const import EVENT_INPUT
from custom_components.domosenso_knob.coordinator import SoundWindow
from custom_components.domosenso_knob.model import KnobSettings, build_model, snapshot_from_dict
from custom_components.domosenso_knob.values import build_values

from .knob_env import focus, go_online, later, make_setup

LEVEL = "sensor.den_audio_sensor_den_sound_level"
OFFSET = "sensor.den_spl_offset"


def den(*, board=True, offset="94.0", offset_attrs=None, level="-32.04", views=None, calibrated=None):
    """A den with a speaker and, with `board`, an audio-sensor board and its offset sensor."""
    states = {"media_player.den_speaker": {"state": "idle", "attributes": {}}, LEVEL: {"state": level}}
    if offset is not None:
        states[OFFSET] = {"state": offset,
                          "attributes": offset_attrs if offset_attrs is not None
                          else {"component": "audio-sensor", "area": "Den"}}
    if calibrated is not None:
        states["input_boolean.den_spl_calibrated"] = {"state": calibrated}
    raw = {"areas": [{"id": "den", "name": "Den"}, {"id": "attic", "name": "Attic"}],
           "entities_by_area": {"den": ["media_player.den_speaker", LEVEL]},
           "states": states,
           "audio_boards": {"den": [{"level": LEVEL, "node": "audio-sensor-den"}]} if board else {}}
    if views is not None:
        raw["settings"] = {"areas": {"den": {"views": views}}}
    return snapshot_from_dict(raw)


def model_of(snap, room="den"):
    return build_model(snap, KnobSettings(), "en", room=room)


def sound_values(snap, samples=(), area="den"):
    return build_values(snap, model_of(snap), area, "sound", sound_samples=samples)["sound"]


def test_model_sound_only_with_board():
    assert model_of(den())["sound"] == {"entity": LEVEL, "offset": OFFSET, "unit": "dB"}
    assert "sound" not in model_of(den(board=False))
    # Another room's board is not the knob's room's.
    assert "sound" not in model_of(den(), room="attic")
    # Sound is a Media subpage: hiding Media hides it too.
    assert "sound" not in model_of(den(views=["light", "climate"]))
    # The protocol's key order: after media.
    keys = list(model_of(den()))
    assert keys.index("sound") == keys.index("media") + 1


def test_model_sound_offset_by_node_name():
    """Without the `area` attribute the offset is found by the board's hostname part."""
    assert model_of(den(offset_attrs={}))["sound"]["offset"] == OFFSET


def test_sound_values_spl_with_offset():
    v = sound_values(den(), samples=[-40.0, -30.0, -35.0])
    # The current reading (-32.04) counts as a sample: avg = 94 + (-137.04 / 4).
    assert v == {"now": 62.0, "min": 54.0, "avg": 59.7, "max": 64.0, "unit": "dB", "online": True}


def test_sound_values_dbfs_without_offset():
    snap = den(offset=None)
    assert model_of(snap)["sound"] == {"entity": LEVEL, "offset": None, "unit": "dBFS"}
    assert sound_values(snap, samples=[-40.04, -30.0]) == {
        "now": -32.0, "min": -40.0, "avg": -34.0, "max": -30.0, "unit": "dBFS", "online": True}
    # An offset without a number is no offset.
    snap = den(offset="unknown")
    assert model_of(snap)["sound"]["unit"] == "dBFS"
    assert sound_values(snap)["unit"] == "dBFS"


def test_sound_db_whether_calibrated_or_not():
    """dB SPL as the Ramka shows it: the offset applies whenever it is a number, an estimate
    (the board's calibrated flag off) too."""
    for flag in ("off", "on", "unavailable", None):
        snap = den(calibrated=flag, offset_attrs={"component": "audio-sensor", "area": "Den", "calibrated": False})
        assert model_of(snap)["sound"] == {"entity": LEVEL, "offset": OFFSET, "unit": "dB"}
        assert sound_values(snap, samples=[-40.0]) == {
            "now": 62.0, "min": 54.0, "avg": 58.0, "max": 62.0, "unit": "dB", "online": True}
    # No number from the offset: dBFS, nothing added.
    for text in ("unknown", "unavailable", "nan"):
        snap = den(offset=text, calibrated="on")
        assert model_of(snap)["sound"] == {"entity": LEVEL, "offset": None, "unit": "dBFS"}
        assert sound_values(snap)["now"] == -32.0


def test_sound_unavailable_offline():
    v = sound_values(den(level="unavailable"), samples=[-40.0])
    assert v == {"now": None, "min": 54.0, "avg": 54.0, "max": 54.0, "unit": "dB", "online": False}
    v = sound_values(den(level="unavailable"))
    assert (v["now"], v["min"], v["avg"], v["max"], v["online"]) == (None, None, None, None, False)


def test_sound_window_drops_older_than_15_min():
    t0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    window = SoundWindow()
    window.add(t0, -50.0)
    window.add(t0 + timedelta(minutes=5), -40.0)
    window.add(t0 + timedelta(minutes=14), -30.0)
    assert window.values(t0 + timedelta(minutes=14)) == [-50.0, -40.0, -30.0]
    assert window.values(t0 + timedelta(minutes=15, seconds=1)) == [-40.0, -30.0]
    assert window.values(t0 + timedelta(minutes=29, seconds=1)) == []
    # Seeded history merges with live samples, in time order, once each.
    window = SoundWindow()
    window.add(t0 + timedelta(minutes=2), -20.0)
    window.seed([(t0, -60.0), (t0 + timedelta(minutes=1), -55.0), (t0 + timedelta(minutes=2), -20.0)])
    assert window.values(t0 + timedelta(minutes=3)) == [-60.0, -55.0, -20.0]


# --- the coordinator ----------------------------------------------------------------------------

BOARD_LEVEL = "sensor.lounge_audio_sensor_lounge_sound_level"
BOARD_OFFSET = "sensor.lounge_spl_offset"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def add_board(hass, entry, device):
    """An audio-sensor board in the knob's room (the lounge), with its offset sensor."""
    lounge = dr.async_get(hass).async_get(device.id).area_id
    board_entry = MockConfigEntry(domain="esphome", data={"device_name": "audio-sensor-lounge", "host": "10.0.0.8"},
                                  unique_id="11:22:33:44:55:66")
    board_entry.add_to_hass(hass)
    board = dr.async_get(hass).async_get_or_create(
        config_entry_id=board_entry.entry_id, connections={(dr.CONNECTION_NETWORK_MAC, "11:22:33:44:55:66")},
        name="Audio sensor Lounge", manufacturer="domosenso", model="audio-sensor")
    dr.async_get(hass).async_update_device(board.id, area_id=lounge)
    er.async_get(hass).async_get_or_create(
        "sensor", "esphome", "11:22:33:44:55:66-sensor-sound_level", config_entry=board_entry,
        device_id=board.id, suggested_object_id="lounge_audio_sensor_lounge_sound_level",
        original_name="Sound level")
    hass.states.async_set(BOARD_LEVEL, "-40.0")
    hass.states.async_set(BOARD_OFFSET, "90.0", {"component": "audio-sensor", "area": "Lounge"})


async def test_sound_pushed_only_while_focused(hass):
    ctx = await make_setup(hass, before=add_board)
    await go_online(ctx)
    assert ctx.knob.last("set_model")["sound"] == {"entity": BOARD_LEVEL, "offset": BOARD_OFFSET, "unit": "dB"}
    await focus(ctx, ctx.lounge.id, "media")
    await later(hass, 1)
    ctx.knob.clear()
    hass.states.async_set(BOARD_LEVEL, "-39.0")
    await hass.async_block_till_done()
    await later(hass, 1)
    assert ctx.knob.calls == []  # not focused on the sound view: nothing goes out

    await focus(ctx, ctx.lounge.id, "sound")
    first = ctx.knob.last("set_values")
    assert first["view"] == "sound"
    assert first["sound"]["now"] == 51.0 and first["sound"]["min"] == 50.0 and first["sound"]["unit"] == "dB"
    ctx.knob.clear()
    # Ten readings within a few milliseconds: one push at once, one after the half second.
    for i in range(10):
        hass.states.async_set(BOARD_LEVEL, str(-30.0 - i))
    await hass.async_block_till_done()
    assert len(ctx.knob.calls) == 1
    await later(hass, 0.6)
    assert ctx.knob.kinds() == ["set_values", "set_values"]
    last = ctx.knob.last("set_values")["sound"]
    assert last["now"] == 51.0 and last["max"] == 60.0 and last["min"] == 50.0

    # Leaving the view stops the pushes.
    await focus(ctx, ctx.lounge.id, "media")
    ctx.knob.clear()
    hass.states.async_set(BOARD_LEVEL, "-20.0")
    await hass.async_block_till_done()
    await later(hass, 1)
    assert ctx.knob.calls == []


async def test_sound_pushes_go_on_after_a_volume_turn(hass):
    """A turn on Sound names the media view (it sets the player's volume) but the knob still shows
    Sound: the level's pushes go on. Only a focus event moves the focus."""
    ctx = await make_setup(hass, before=add_board)
    await go_online(ctx)
    await focus(ctx, ctx.lounge.id, "sound")
    hass.bus.async_fire(EVENT_INPUT, {"device_id": ctx.device.id, "knob": "knob-one", "area": ctx.lounge.id,
                                      "view": "media", "kind": "turn", "target": "", "value": "2"})
    await hass.async_block_till_done()
    await later(hass, 1)
    ctx.knob.clear()
    hass.states.async_set(BOARD_LEVEL, "-25.0")
    await hass.async_block_till_done()
    await later(hass, 1)
    assert ctx.knob.last("set_values")["view"] == "sound"
    assert ctx.knob.last("set_values")["sound"]["now"] == 65.0


def screen(ctx, target):
    ctx.hass.bus.async_fire(EVENT_INPUT, {"device_id": ctx.device.id, "knob": "knob-one", "area": "",
                                          "view": "", "kind": "screen", "target": target, "value": "0"})


async def test_sound_pushes_wait_while_the_screen_is_off(hass):
    """Nobody sees the level on an off screen: no pushes; back on, the current level at once."""
    ctx = await make_setup(hass, before=add_board)
    await go_online(ctx)
    await focus(ctx, ctx.lounge.id, "sound")
    screen(ctx, "off")
    await hass.async_block_till_done()
    await later(hass, 1)
    ctx.knob.clear()
    for level in ("-30.0", "-25.0"):
        hass.states.async_set(BOARD_LEVEL, level)
        await hass.async_block_till_done()
        await later(hass, 1)
    assert "set_values" not in ctx.knob.kinds()
    screen(ctx, "on")
    await hass.async_block_till_done()
    assert ctx.knob.last("set_values")["sound"]["now"] == 65.0
    ctx.knob.clear()
    hass.states.async_set(BOARD_LEVEL, "-30.0")
    await hass.async_block_till_done()
    await later(hass, 1)
    assert ctx.knob.last("set_values")["view"] == "sound"


async def test_a_hello_takes_the_screen_as_on(hass):
    """A reconnect starts lit: the knob reports an off screen again after its hello."""
    ctx = await make_setup(hass, before=add_board)
    await go_online(ctx)
    await focus(ctx, ctx.lounge.id, "sound")
    screen(ctx, "off")
    await hass.async_block_till_done()
    assert ctx.entry.runtime_data._screen_off
    await later(hass, 3)
    hass.bus.async_fire(EVENT_INPUT, {"device_id": ctx.device.id, "knob": "knob-one", "area": "",
                                      "view": "", "kind": "hello", "target": "2", "value": "0"})
    await hass.async_block_till_done()
    assert not ctx.entry.runtime_data._screen_off


async def test_sound_window_seeded_from_recorder(hass):
    """The window starts from the recorder's last 15 minutes, read in an executor job."""
    now = datetime.now(UTC)
    calls = []

    def history(hass_, entity_id, start):
        calls.append((entity_id, start))
        return [(now - timedelta(minutes=10), -70.0), (now - timedelta(minutes=5), -10.0)]

    with patch.object(coordinator_module, "recorder_history", history):
        ctx = await make_setup(hass, before=add_board)
        await hass.async_block_till_done()
    assert calls and calls[0][0] == BOARD_LEVEL
    assert timedelta(minutes=14) < now - calls[0][1] <= timedelta(minutes=16)
    await go_online(ctx)
    await focus(ctx, ctx.lounge.id, "sound")
    sound = ctx.knob.last("set_values")["sound"]
    assert (sound["min"], sound["max"]) == (20.0, 80.0)


async def test_no_sound_without_board(hass):
    ctx = await make_setup(hass)
    await go_online(ctx)
    assert "sound" not in ctx.knob.last("set_model")



async def test_sound_unit_follows_offset_number(hass):
    """The offset's number, not the calibrated flag, switches model and values between dBFS and dB
    together."""
    flag = "input_boolean.lounge_spl_calibrated"

    def board_without_offset(hass_, entry, device):
        add_board(hass_, entry, device)
        hass_.states.async_set(BOARD_OFFSET, "unavailable", {"component": "audio-sensor", "area": "Lounge"})
        hass_.states.async_set(flag, "off")

    ctx = await make_setup(hass, before=board_without_offset)
    await go_online(ctx)
    assert ctx.knob.last("set_model")["sound"] == {"entity": BOARD_LEVEL, "offset": None, "unit": "dBFS"}
    await focus(ctx, ctx.lounge.id, "sound")
    sound = ctx.knob.last("set_values")["sound"]
    assert (sound["now"], sound["unit"]) == (-40.0, "dBFS")
    ctx.knob.clear()

    hass.states.async_set(BOARD_OFFSET, "95.0", {"component": "audio-sensor", "area": "Lounge", "calibrated": False})
    await hass.async_block_till_done()
    await later(hass, 1)
    assert ctx.knob.kinds() == ["set_model", "set_values"]
    assert ctx.knob.last("set_model")["sound"] == {"entity": BOARD_LEVEL, "offset": BOARD_OFFSET, "unit": "dB"}
    sound = ctx.knob.last("set_values")["sound"]
    assert (sound["now"], sound["unit"]) == (55.0, "dB")
    ctx.knob.clear()

    # The flag says nothing about the unit.
    hass.states.async_set(flag, "on")
    await hass.async_block_till_done()
    await later(hass, 1)
    assert "set_model" not in ctx.knob.kinds()
    hass.states.async_set(flag, "off")
    await hass.async_block_till_done()
    await later(hass, 1)
    assert "set_model" not in ctx.knob.kinds()

    hass.states.async_set(BOARD_OFFSET, "unknown", {"component": "audio-sensor", "area": "Lounge"})
    await hass.async_block_till_done()
    await later(hass, 1)
    assert ctx.knob.last("set_model")["sound"]["unit"] == "dBFS"
    assert ctx.knob.last("set_values")["sound"]["unit"] == "dBFS"


def test_sound_window_stays_bounded_without_values():
    """Readings are dropped as they age even while nobody asks for the values; an out-of-order
    reading finds its place."""
    t0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    window = SoundWindow()
    for second in range(30 * 60):
        window.add(t0 + timedelta(seconds=second), -40.0)
    assert len(window) <= 15 * 60 + 1
    window.add(t0 + timedelta(minutes=20, milliseconds=500), -10.0)  # older than the newest, still in the window
    values = window.values(t0 + timedelta(minutes=30))
    assert -10.0 in values and len(values) <= 15 * 60 + 2
    window.add(t0, -99.0)  # older than the window: dropped
    assert -99.0 not in window.values(t0 + timedelta(minutes=30))


def test_sound_steady_level_keeps_min_avg_max():
    """A constant reading makes no state change: the current reading still counts."""
    v = sound_values(den(level="-32.0"), samples=[])
    assert (v["now"], v["min"], v["avg"], v["max"]) == (62.0, 62.0, 62.0, 62.0)
    v = sound_values(den(level="-32.0"), samples=[-40.0])
    assert (v["min"], v["max"]) == (54.0, 62.0)
    # The current reading is already the window's last sample: not counted twice.
    v = sound_values(den(level="-32.0"), samples=[-40.0, -32.0])
    assert v["avg"] == 58.0


def test_sound_non_finite_readings_are_none():
    for text in ("nan", "inf", "-inf"):
        v = sound_values(den(level=text), samples=[])
        assert (v["now"], v["min"], v["avg"], v["max"]) == (None, None, None, None)
        assert model_of(den(offset=text))["sound"]["unit"] == "dBFS"
    assert coordinator_module._reading(type("S", (), {"state": "nan"})()) is None


async def test_sound_seed_retried_on_first_focus(hass):
    """Right after a Home Assistant start the recorder may not be ready: an empty seed is tried
    again when the sound view is first shown."""
    now = datetime.now(UTC)
    answers = [[], [(now - timedelta(minutes=10), -70.0)]]
    calls = []

    def history(hass_, entity_id, start):
        calls.append(entity_id)
        return answers[min(len(calls), len(answers)) - 1]

    with patch.object(coordinator_module, "recorder_history", history):
        ctx = await make_setup(hass, before=add_board)
        await go_online(ctx)
        assert len(calls) == 1
        await focus(ctx, ctx.lounge.id, "sound")
        await later(hass, 1)
        assert len(calls) == 2
        assert ctx.knob.last("set_values")["sound"]["min"] == 20.0
        await focus(ctx, ctx.lounge.id, "media")
        await focus(ctx, ctx.lounge.id, "sound")
        await hass.async_block_till_done()
        assert len(calls) == 2  # seeded: not read again


def test_manifest_after_recorder():
    import json
    from pathlib import Path
    manifest = json.loads((Path(coordinator_module.__file__).parent / "manifest.json").read_text())
    assert "recorder" in manifest.get("after_dependencies", [])


def test_sound_values_include_media():
    """A volume turn on the Sound page starts from the player's current volume."""
    snap = den()
    model = model_of(snap)
    sound = build_values(snap, model, "den", "sound", sound_samples=[])
    assert sound["media"] == build_values(snap, model, "den", "media")["media"] == {"state": "idle"}
    snap = den(board=False)
    assert "media" not in build_values(snap, model_of(snap), "attic", "sound")  # not the room: no player


def test_sound_strings():
    from custom_components.domosenso_knob.const import STRINGS
    expected = {"en": ("min", "avg", "max"), "de": ("min", "Ø", "max"), "pl": ("min", "śr.", "maks.")}
    for lang, words in expected.items():
        strings = build_model(den(), KnobSettings(), lang, room="den")["strings"]
        assert (strings["sound_min"], strings["sound_avg"], strings["sound_max"]) == words
        assert set(STRINGS[lang]) == set(STRINGS["en"])
