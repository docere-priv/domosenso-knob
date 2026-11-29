# /// script
# requires-python = ">=3.13"
# dependencies = ["aioesphomeapi"]
# ///
"""Talk protocol v1 to a knob over the ESPHome native API, as Home Assistant's integration does,
without Home Assistant.

It connects with the device's API key, builds a model of an invented demo home with the
integration's own `build_model`, sends it with the settings and the values of the knob's focus,
then prints every `esphome.knob_input` event, what `event_to_calls` would call for it, and
applies those calls to the demo states so the next values push confirms them (as the coordinator
does, 0.25 s debounced). Ctrl-C prints a summary of the turn events: how many, the most in any
second, the shortest gap and the last value.

    uv run tools/knob_probe.py --host knob-sofa.local --secrets <esphome dir>/secrets.yaml

The API key is read from `api_encryption_key` in the secrets file and never printed. Events reach
an aioesphomeapi client whether or not Home Assistant would allow the device to perform actions.
Development only: nothing here ships with the integration.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from dataclasses import replace
from pathlib import Path

from aioesphomeapi import APIClient, HomeassistantServiceCall, LogLevel

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from custom_components.domosenso_knob.const import PROTOCOL_VERSION  # noqa: E402
from custom_components.domosenso_knob.dispatch import event_to_calls  # noqa: E402
from custom_components.domosenso_knob.model import (  # noqa: E402
    EntityState, KnobSettings, QuickAction, build_model, snapshot_from_dict)
from custom_components.domosenso_knob.values import build_values  # noqa: E402

SELECT_SOURCE = 2048
# Invented names only: this file is public.
DEMO = {
    "areas": [{"id": "living_room", "name": "Living room"}, {"id": "kitchen", "name": "Kitchen"},
              {"id": "studio", "name": "Studio"}],
    "entities_by_area": {
        "living_room": ["media_player.living_room_speaker", "light.living_room", "scene.living_room_evening",
                        "scene.living_room_bright"],
        "kitchen": ["light.kitchen", "scene.kitchen_cooking"],
        "studio": ["media_player.studio_radio"],
    },
    "states": {
        "media_player.living_room_speaker": {"state": "playing", "attributes": {
            "friendly_name": "Speaker", "supported_features": SELECT_SOURCE | 4 | 16 | 32 | 16384,
            "source_list": ["Streaming", "TV", "Vinyl"], "source": "Streaming", "volume_level": 0.34,
            "media_title": "Morning Light", "media_artist": "The Example Band"}},
        "media_player.studio_radio": {"state": "off", "attributes": {"friendly_name": "Radio", "volume_level": 0.2}},
        "light.living_room": {"state": "on", "attributes": {"friendly_name": "Living room", "brightness": 153}},
        "light.kitchen": {"state": "off", "attributes": {"friendly_name": "Kitchen"}},
        "scene.living_room_evening": {"state": "2026-11-28T18:00:00+00:00", "attributes": {"friendly_name": "Evening"}},
        "scene.living_room_bright": {"state": "2026-11-28T08:00:00+00:00", "attributes": {"friendly_name": "Bright"}},
        "scene.kitchen_cooking": {"state": "unknown", "attributes": {"friendly_name": "Cooking"}},
        "script.movie_night": {"state": "off", "attributes": {"friendly_name": "Movie night"}},
        "scene.all_off": {"state": "unknown", "attributes": {"friendly_name": "All off"}},
        "script.music_on": {"state": "off", "attributes": {"friendly_name": "Music"}},
    },
}
ACTIONS = (
    QuickAction("script.movie_night", "Movie", "mdi:television"),
    QuickAction("scene.all_off", "All off", "mdi:power", confirm=True),
    QuickAction("script.music_on", "Music", "mdi:music", area="living_room"),
)


def read_key(secrets: Path) -> str:
    match = re.search(r"^api_encryption_key:\s*[\"']?([^\"'\s#]+)", secrets.read_text(), re.M)
    if not match:
        sys.exit(f"no api_encryption_key in {secrets}")
    return match.group(1)


class Probe:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.t0 = time.monotonic()
        self.snapshot = snapshot_from_dict(DEMO)
        self.states: dict[str, EntityState] = dict(self.snapshot.states)
        self.settings = KnobSettings(dim_after_s=args.dim_after, dim_level=args.dim_level,
                                     start_view=args.start_view, actions=ACTIONS)
        self.model = build_model(self.snapshot, self.settings, args.lang, room=args.room or None)
        self.focus = ("_home", "overview")
        self.client: APIClient | None = None
        self.services: dict[str, object] = {}
        self.turns: list[tuple[float, int]] = []
        self.push_task: asyncio.Task | None = None
        self.disconnected = asyncio.Event()

    def stamp(self) -> str:
        return f"{time.monotonic() - self.t0:8.3f}"

    def say(self, text: str) -> None:
        print(f"{self.stamp()}  {text}", flush=True)

    # -- down --

    async def call(self, suffix: str, variable: str, payload) -> None:
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        service = self.services.get(suffix)
        if service is None:
            self.say(f"!! the knob has no action {suffix}")
            return
        await self.client.execute_service(service, {variable: text})
        size = f" ({len(text.encode())} bytes)" if suffix == "knob_set_model" else ""
        self.say(f">> {suffix}{size}: {text if len(text) < 160 else text[:157] + '...'}")

    def values(self) -> dict:
        snap = replace(self.snapshot, states=self.states)
        return build_values(snap, self.model, *self.focus)

    async def push_values(self, delay: float = 0.25) -> None:
        await asyncio.sleep(delay)
        await self.call("knob_set_values", "values", self.values())

    def schedule_push(self) -> None:
        if self.push_task and not self.push_task.done():
            self.push_task.cancel()
        self.push_task = asyncio.create_task(self.push_values())

    async def send_all(self) -> None:
        await self.call("knob_set_model", "model", self.model)
        await self.call("knob_set_settings", "settings", {
            "v": PROTOCOL_VERSION, "dim_after_s": self.settings.dim_after_s, "dim_level": self.settings.dim_level,
            "active_level": self.settings.active_level, "start_view": self.settings.start_view,
            "volume_step": self.settings.volume_step, "brightness_step": self.settings.brightness_step})
        await self.push_values(0)

    # -- up --

    def on_service_call(self, call: HomeassistantServiceCall) -> None:
        if not call.is_event:
            self.say(f"?? action call {call.service} {call.data}")
            return
        data = dict(call.data)
        self.say(f"<< {call.service} {json.dumps(data, ensure_ascii=False)}")
        if call.service != "esphome.knob_input":
            return
        kind = data.get("kind")
        if data.get("area"):
            self.focus = (data["area"], data.get("view", ""))
        if kind == "turn":
            self.turns.append((time.monotonic(), int(float(data.get("value", "0")))))
        if kind == "focus":
            asyncio.create_task(self.push_values(0))
            return
        calls = event_to_calls(data, self.model, self.settings, states=self.states)
        for domain, service, sdata in calls:
            self.say(f"   -> {domain}.{service} {sdata}")
            self.apply(domain, service, sdata)
        if calls:
            self.schedule_push()

    def apply(self, domain: str, service: str, data: dict) -> None:
        """The demo home's reaction to a call, enough for the next values push to confirm it."""
        eid = data.get("entity_id")
        old = self.states.get(eid)
        if old is None:
            return
        attrs = dict(old.attributes)
        state = old.state
        if service == "volume_set":
            attrs["volume_level"] = data["volume_level"]
        elif service == "media_play_pause":
            state = "paused" if state == "playing" else "playing"
        elif service == "turn_on" and domain == "media_player":
            state = "idle"
        elif service == "select_source":
            attrs["source"] = data["source"]
        elif domain == "light" and service == "turn_on":
            state, attrs["brightness"] = "on", round(data["brightness_pct"] * 255 / 100)
        elif domain == "light" and service == "turn_off":
            state = "off"
        elif domain == "scene":
            state = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
        self.states[eid] = EntityState(state, attrs)

    def summary(self) -> None:
        if not self.turns:
            print("no turn events")
            return
        times = [t for t, _ in self.turns]
        most = max(sum(1 for u in times if t <= u < t + 1.0) for t in times)
        gaps = [b - a for a, b in zip(times, times[1:])]
        print(f"turn events: {len(self.turns)}, most in any 1 s: {most}, "
              f"shortest gap: {min(gaps) * 1000:.0f} ms" if gaps else f"turn events: {len(self.turns)}", end="")
        print(f", last value: {self.turns[-1][1]}")

    # -- connection --

    async def run(self) -> None:
        key = read_key(Path(self.args.secrets).expanduser())
        while True:
            self.disconnected.clear()
            self.client = APIClient(self.args.host, self.args.port, None, noise_psk=key, client_info="knob-probe")
            try:
                await self.client.connect(on_stop=self.on_stop, login=True)
            except Exception as err:  # noqa: BLE001 - any failure: try again
                self.say(f"!! connect failed: {err}; again in 3 s")
                await asyncio.sleep(3)
                continue
            info = await self.client.device_info()
            _, services = await self.client.list_entities_services()
            self.services = {s.name: s for s in services}
            self.say(f"connected to {info.name} (ESPHome {info.esphome_version}); actions: {sorted(self.services)}")
            # A state subscription is what makes the knob count Home Assistant as there (online).
            self.client.subscribe_states(lambda state: None)
            self.client.subscribe_service_calls(self.on_service_call)
            if self.args.logs:
                self.client.subscribe_logs(self.on_log, log_level=LogLevel.LOG_LEVEL_DEBUG)
            if self.args.duty_sweep:
                await self.sweep()
                return
            await self.send_all()
            if self.args.screen:
                await self.call("knob_set_screen", "mode", self.args.screen)
            await self.disconnected.wait()
            self.say("!! disconnected; reconnecting")
            await asyncio.sleep(2)

    async def sweep(self) -> None:
        """Backlight duties for finding the lowest visible one: nothing else is sent, so a knob that
        Home Assistant drives keeps its model. Any touch or turn ends the test duty."""
        for permille in self.args.duty_sweep:
            await self.call("knob_set_screen", "mode", f"duty:{permille}")
            self.say(f"== duty {permille / 10:.1f} % for {self.args.sweep_s} s")
            await asyncio.sleep(self.args.sweep_s)
        await self.call("knob_set_screen", "mode", "on")

    def on_log(self, msg) -> None:
        line = msg.message.decode(errors="replace") if isinstance(msg.message, bytes) else str(msg.message)
        if "[knob" in line or "knob:" in line:
            self.say(f"   log {re.sub(r'\x1b\[[0-9;]*m', '', line)}")

    async def on_stop(self, expected: bool) -> None:
        self.disconnected.set()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", required=True, help="the knob, e.g. knob-sofa.local")
    parser.add_argument("--secrets", required=True, help="the ESPHome secrets.yaml with api_encryption_key")
    parser.add_argument("--lang", default="en", choices=["en", "de", "pl"])
    parser.add_argument("--start-view", default="last", help="last | launcher | app:<shortcuts|media|light|room|home>")
    parser.add_argument("--room", default="living_room", help="the knob's room in the demo home ('' for none)")
    parser.add_argument("--dim-after", type=int, default=20)
    parser.add_argument("--dim-level", type=int, default=5)
    parser.add_argument("--screen", choices=["on", "dim", "off"], help="send knob_set_screen once connected")
    parser.add_argument("--logs", action="store_true", help="print the knob's own log lines")
    parser.add_argument("--duty-sweep", type=lambda v: [int(x) for x in v.split(",")],
                        help="only show these backlight duties (per mille, e.g. 2,5,10,20,40), then on")
    parser.add_argument("--sweep-s", type=float, default=5.0, help="seconds per duty of --duty-sweep")
    parser.add_argument("--port", type=int, default=6053)
    args = parser.parse_args()
    probe = Probe(args)
    try:
        asyncio.run(probe.run())
    except KeyboardInterrupt:
        pass
    finally:
        probe.summary()


if __name__ == "__main__":
    main()
