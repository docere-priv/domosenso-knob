"""recorder_history against a real (in-memory) recorder. Apart from test_sound.py: the recorder
fixture must be set up before `hass`, which that module's autouse fixture requests first."""
from datetime import UTC, datetime, timedelta

from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

from custom_components.domosenso_knob.coordinator import recorder_history

LEVEL = "sensor.den_audio_sensor_den_sound_level"


async def test_recorder_history_reads_the_recorder(recorder_mock, hass):
    """Numbers only, since `start`, read off the event loop."""
    start = datetime.now(UTC) - timedelta(minutes=15)
    for state in ("-41.5", "unavailable", "-38.0"):
        hass.states.async_set(LEVEL, state)
        await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    samples = await hass.async_add_executor_job(recorder_history, hass, LEVEL, start)
    assert [value for _, value in samples] == [-41.5, -38.0]
    assert await hass.async_add_executor_job(recorder_history, hass, "sensor.none", start) == []
