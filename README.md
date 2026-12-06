# Domosenso Knob

A Home Assistant custom integration (`domosenso_knob`) that drives the Domosenso **knob**: a
handheld round controller (Guition JC3636K718C, ESP32-S3, 1.8" round touch display, a detent knob,
an LED ring, haptics) running fixed ESPHome firmware. The knob is a remote for the room its Home
Assistant device is assigned to: a launcher with that room's apps (Shortcuts, Media, Light, Room,
and Home for the apartment and the other rooms). This integration tells the firmware what the room
has (its player, light, scenes, sensors and quick actions) and what Home summarises, and turns the
knob's events into service calls. A new room needs no firmware build; a knob in no area shows Home
only and asks to be assigned to an area.

The firmware is the `knob` component of the [Domosenso catalog](https://github.com/zerostorypoints/domosenso)
([its README](https://github.com/zerostorypoints/domosenso/blob/main/components/knob/README.md):
the board, the first flash, using the knob). The protocol between the two is specified there as
[SPEC-059](https://github.com/zerostorypoints/domosenso/blob/main/.ai/specs/SPEC-059-2026-11-28-knob.md).

## Requirements

- Home Assistant 2026.9 or newer (Python 3.14.2 or newer, as Home Assistant's own floor).
- The ESPHome integration, with the knob adopted in it.
- The knob running the firmware of the catalog component `knob` (ESPHome project
  `domosenso.knob`). Firmware and integration pair by protocol version:

  | domosenso_knob | protocol | knob (catalog component) |
  |---|---|---|
  | 0.1.0 | v1 | 0.1.0 |
  | unreleased | v2 (the knob's room) | unreleased |

  On a mismatch the knob shows "Update the integration".

## Install

With HACS: HACS → ⋮ → Custom repositories → `https://github.com/docere-priv/domosenso-knob`, type
**Integration** → Add. Then download **Domosenso Knob** and restart Home Assistant.

By hand: copy `custom_components/domosenso_knob/` into your Home Assistant configuration's
`custom_components/` directory and restart.

## Set up

1. Flash the knob with the firmware from the catalog component `knob` (its README: a factory backup,
   the factory image over USB, then the device file over the air), and adopt the node in
   **Settings → Devices & services → ESPHome** with its API key.
2. **Allow the device to perform Home Assistant actions** is *not* needed, leave it off: Home
   Assistant's ESPHome integration passes the knob's `esphome.*` events without it, and Home
   Assistant calling the knob's own actions (`knob_set_model` and the others) never needs it.
3. Add the integration: **Settings → Devices & services → Add integration → Domosenso Knob**, and
   pick the knob from the list of ESPHome devices of the project `domosenso.knob`. One entry per
   knob.

The integration then builds the model from your areas, media players, lights, scenes and sensors,
and sends it to the knob whenever it changes. The knob leaves "Waiting for Home Assistant" and shows
the Apartment.

## Settings

### Entities

Each knob gets these entities on its device (entity category `config`; Home Assistant names them
after the device, so a knob in an area may get the area's name in front):

| entity | what | range | default |
|---|---|---|---|
| `number.<knob>_dim_after` | seconds without a touch or turn before the screen dims | 5-600 s | 20 |
| `number.<knob>_off_after` | seconds without a touch or turn before the screen goes off, to save the battery; `0` never; at or below dim after the knob goes straight to off | 0-3600 s, step 5 | 60 |
| `number.<knob>_wi_fi_off_after` (translation key `wifi_off_after`) | minutes without a touch or turn before the knob switches its Wi-Fi off, to save the battery; `0` never | 0-1440 min, step 5 | 15 |
| `number.<knob>_dim_level` | backlight level when dimmed, mapped onto the visible range | 1-50 % | 10 |
| `number.<knob>_active_brightness` | backlight level when in use (translation key `active_level`) | 10-100 % | 40 |
| `number.<knob>_volume_step` | volume change per detent | 1-20 % | 1 |
| `number.<knob>_brightness_step` | brightness change per detent | 1-25 % | 5 |
| `select.<knob>_start_view` | the screen after a wake: `last` (last used), `launcher`, or an app the room has: `app:shortcuts`, `app:media`, `app:light`, `app:room` (when the room has Climate & air readings), `app:screen:<sensor>` (one per Screen app; an older `app:screen` is the first), `app:home`. A v1 value (`_home`, `mode:*`, `<area>/<view>`) reads as `last` | | `last` |
| `switch.<knob>_screen_<prefix>` | one per screen with the screen contract (`sensor.<prefix>_screen`): its Screen app on the knob's ring; a screen found later gets its switch, on; a screen gone keeps its switch, unavailable. Replaces the `screen` select of 0.x: its choice is migrated once (`none`: every screen off; a chosen screen: the others off) | on / off | on |

The screen has three states: active, dimmed after `dim_after`, off after `off_after` (the knob sends
`off_after_s` in `knob_set_settings`, an additive key of protocol v1). The radar link switches the
screen on and off on its own, independent of these timers.

After `wifi_off_after` the knob switches its Wi-Fi off (`wifi_off_after_min` in
`knob_set_settings`). While it is off Home Assistant cannot reach the knob; its entities stay
available (the firmware's `deep_sleep` component tells HA's ESPHome integration to expect the
absence), so that is normal, not an error. On wake the knob reconnects when Home Assistant notices
it again (usually seconds; Home Assistant backs off up to a minute) and says `hello`; the
integration detects the reconnect by that `hello` and sends the model, the settings and the values
again. The radar link cannot wake a knob whose Wi-Fi is off.

### Per-room settings, quick actions and the radar link

The rest lives in the integration's own storage (`.storage/domosenso_knob.<entry_id>`), one entry
per Home Assistant area plus the apartment's quick actions and the radar link:

```json
{"areas": {"<area_id>": {"visible": true, "position": 0, "views": ["media", "light", "climate"],
                         "media_player": null, "scenes": null, "actions": [],
                         "zones": [], "on_scenes": {}}},
 "home_actions": [], "radar": {"enabled": false, "entity_id": null}}
```

- `views` decides what the knob offers of the room: without `media` the room has no Media app,
  without `light` no Light app, without `climate` no Room app; Home's summary of the room shows
  the same parts. An area with no view, or not visible, is left out of Home (the knob's own room
  stays its room).
- `media_player: null` is the default player (the rooms sensor's, else the area's); `scenes: null`
  (or an empty list) is all the area's scenes in the default order, up to 24. A chosen player that
  Home Assistant no longer has falls back to the default; a favourite scene that is gone is left
  out of the list, and only when all of them are gone are all the area's scenes used. A quick action
  or a radar sensor that is gone is not used. Each gone entity is warned about once in the log; the
  store keeps the choice for when it comes back.
- `zones` lists the lights the Light app offers after the room's own light, in order (a Hue zone
  is a light group); up to 6 targets in all reach the knob, each with up to 24 scenes (a zone's are
  its Hue group's). A tap "on" activates the target's scene in `on_scenes` (`{light: scene}`, a patch
  merges into it, `null` removes one), else its Hue smart scene (the time-of-day scene of its Hue
  group, such as "Natural light"), else turns the light on as it was. A gone zone is left out; a gone
  `on_scenes` scene falls back to the smart scene.
- A quick action is `{entity_id, label, icon, confirm}`: one of your own `automation`, `script`,
  `scene`, `button` or `input_button` entities; an automation is started with
  `automation.trigger` and keeps its conditions. Up to 12 per list reach the knob. The knob draws
  the icon when it is in its MDI subset (`knob_icons.json`, a copy of the catalog's
  `components/knob/icons.yaml`); any other icon draws as the generic `mdi:gesture-tap`.
- The radar link switches the knob's screen on when someone comes back (a presence sensor turns
  on after it was off for 5 minutes or more, or after no reading), and off once the sensor has
  stayed off for 5 minutes (`RADAR_AWAY_S`). A short off between two ons, as a sensor flaps while
  someone sits still, does nothing: each such wake cost battery. An unavailable or unknown sensor
  never switches it off. Without it the screen only dims.

The prototype's `text.<knob>_quick_actions` entity is moved into the store on the first start and
removed.

### The settings card

The catalog component `knob` ships the **Knob settings** dashboard with `custom:knob-settings-card`
(rendered by `domosenso`, for admins). The card edits everything above and shows the number
entities as rows that open Home Assistant's more-info. Card options: `entry_id` (optional: without
it, the one loaded knob; with two knobs, one card per `entry_id`) and `lang`.

### Websocket API

Two commands, for admins only:

- `domosenso_knob/settings` `{entry_id}` returns `{settings, knob_area, areas, players, scenes,
  actions_available, lights, scenes_by_light, on_scene_defaults, radar_candidates, icons}`: the
  stored settings, the knob's room (`{id, name, light}` of its device's area, `light` its own light or `null`; `null` when it has none) and
  the choices (areas and what each has, players, each area's scenes, the entities a quick action can
  start, every light for `zones`, the scenes each light can offer for `on_scenes`
  (`{light: [{id, label}]}`: the room's light its room's scenes, any other its Hue group's), each
  light's smart scene (`{light: scene}`), presence sensors, the MDI names the knob draws).
- `domosenso_knob/settings/update` `{entry_id, patch}` deep-merges a patch (objects merge, lists
  are replaced, `null` puts a setting back to its default) and returns `{settings}`.

The knob gets a change at once, or on its next connect.

## Where the rooms come from

By default the rooms are your Home Assistant areas, in registry order, each with its first media
player, its light group or first light, and its temperature, humidity and air sensors found by
device class. If the optional template sensor `sensor.knob_home_rooms` exists, its rooms come
first: its attribute `rooms` lists them in the order and with the media players, lights and sensors
you choose (its state is the number of rooms), and Home Assistant's other areas follow. The catalog's `knob` component
renders this sensor from a home's inputs; you can also define it yourself:

```yaml
template:
  - sensor:
      - name: Knob home rooms
        unique_id: knob_home_rooms
        default_entity_id: sensor.knob_home_rooms
        state: "1"
        attributes:
          rooms: >-
            [{"id": "living_room", "area": "living_room", "name": "Living room",
              "media": ["media_player.living_room_speaker"], "lights": ["light.living_room"],
              "climate": {"temperature": "sensor.living_room_temperature"},
              "air": {"co2": "sensor.living_room_co2"}}]
```

A room has a string `id` and, optionally, `area` (the Home Assistant area id, else the `id`),
`name`, `media`, `lights`, `climate` (`temperature`, `humidity`) and `air` (`score`, `co2`,
`pm2_5`, `voc`, `nox`). A room whose area Home Assistant does not have stays out.

With the catalog's Pocket, its home store gives each area's type (an outside area comes last in
Climate & air). Climate & air's levels (good, fair, poor) come from the catalog's `climate-air`
helpers (`input_number.climate_air_<reading>_fair|poor`,
`input_number.climate_air_<room>_temp_low|high`, `humidity_low|high`), as Pocket judges them;
without helpers they are null and the knob shows no colours.

## What the knob sends, and what the integration calls

| the person | the knob sends (`esphome.knob_input`) | the integration calls |
|---|---|---|
| turns on Media | `turn`, the new volume 0-100 | `media_player.volume_set` |
| turns on Light | `turn`, `target` the light target's entity id, the new brightness 0-100 | `light.turn_on` `brightness_pct`; a light group: only its members that are on, by the same change, so a scene keeps its balance |
| taps Light | `tap` `toggle:<light>` | on: `light.turn_off`; off: `scene.turn_on` of the target's `on_scene`, else `light.turn_on` (its last state) |
| taps a Media button | `tap` `play`, `next` or `prev` | `media_play_pause`, `media_next_track`, `media_previous_track` |
| picks an input on the wheel | `action` `source:<name>` | `media_player.select_source` (an input the player no longer has is refused) |
| picks a scene on the wheel | `action` `scene.<id>` (a scene of any light target) | `scene.turn_on` |
| runs a quick action | `action` `<entity id>` | `automation.trigger`, `script.turn_on`, `scene.turn_on`, `button.press`, `input_button.press` |
| picks a page on a Screen app (the wheel settles) | `action` `screen:<id>@<sensor>`, view `screen` | `script.turn_on` of `script.<prefix>_screen_show` with `variables: {screen: <id>}` (an id not in the screen's `screens` is refused) |
| taps a Screen app | `tap` `play@<sensor>`, view `screen` | `script.turn_on` of `script.<prefix>_resume` while paused, else `script.<prefix>_pause` while the screen is `pausable` (else nothing) |
| swipes ← or → on a Screen app | `swipe` `left@<sensor>` or `right@<sensor>`, view `screen` | `script.turn_on` of `script.<prefix>_view_step` with `variables: {step: 1}` (left) or `{step: -1}` (right), only while the screen has `views` |
| moves to a room or a view | `focus` | none; the integration pushes that view's values |
| (the knob connects to Home Assistant) | `hello`, `target` its protocol version (`"2"`), `area` and `view` empty | none; the integration sends model, settings and values again |
| the screen goes off, or comes back from off (also after a `hello` while off) | `screen`, `target` `off` or `on`, `area` and `view` empty | none; while off, Sound's once-a-second level pushes wait, and `on` sends the current values at once |

Every call is the knob's room's: Media is the room's own player (the area's `media_player`
setting, else its default), even while another room plays; an event for another area calls
nothing. Shortcuts are the room's quick actions, then the apartment's. The Screen app's events call
nothing while the screen is not rotating (its state `off`, `controls`, `calendar` or unavailable).

## Protocol v2

Protocol v1 is specified in the catalog as
[SPEC-059](https://github.com/zerostorypoints/domosenso/blob/main/.ai/specs/SPEC-059-2026-11-28-knob.md);
v2 keeps its transport and changes the model to the knob's room: four ESPHome actions down
(`knob_set_model`, `knob_set_values`, `knob_set_settings`, `knob_set_screen`), one event up
(`esphome.knob_input` with
`{knob, area, view, kind, target, value}`; `kind` is `turn`, `tap`, `action`, `swipe` (view
`screen` only), `focus`, `hello` or `screen`). The knob says `hello` once on every Home Assistant connection (a reboot, a Wi-Fi-off
wake, a dropped connection), and again 5 s later and every 30 s while it has no model (at most
10 times); each hello gets model, settings and values for the start view, hellos within 2 s of each
other count once. HA's ESPHome integration keeps a knob with deep sleep available across a
disconnect, so its entities alone do not show a reconnect; the integration still also connects
when they come back from unavailable (older firmware without `hello`). The model is
`{v: 2, lang, strings, room: {id, label, climate} | null, apps, media?, sound?, light?, shortcuts?, screens?, screen?, home}`
(`light`: `{targets: [{entity, label, scenes: [{id, label}], on_scene}]}`, the room's light named by
the room, then its zones; its values `{targets: [{on, brightness, scene}]}` in the same order):
`apps` in the launcher's order (`shortcuts`, `media`, `light`, `screen`, `home`), only those with
something behind them; `home` the overview (`_home`) then the other rooms with something to summarise. The
room's `launcher` values bundle its summary with its player's and light's values; `carousel`
values are a room's summary, `_home` the overview.

### The Screen app

A screen that offers the **screen contract** (the catalog's Ramka): `sensor.<prefix>_screen` with
the attributes `screen_contract: 1`, `label`, `area`, `screens` (`[{id, label, icon}]`, in rotation
order), `paused`, `pausable` (whether the screen on now can be paused: false while the music shows in
takeover and outside the rotation) and `views`; its state is the screen shown (`climate`, `air`, `plants`, `photos`,
`status`, `music`) or `off`, `controls`, `calendar` when it is not rotating. Its scripts are named
by the sensor: `script.<prefix>_screen_show` (field `screen`), `script.<prefix>_pause`,
`script.<prefix>_resume`, `script.<prefix>_view_step` (field `step`).

The integration finds every `sensor.*_screen` with `screen_contract: 1`; each is a **Screen app** of
its own (SPEC-059 amendment 26) while its switch is on: at most 3, those whose `area` is the knob's
room first, then the others, each group by label. The model carries `screens: [{entity, label,
tint}]` (`label`: the screen's own, e.g. "Ramka", the app's name on the ring; `tint`: its colour,
`purple` for `component: ramka`, `pink` for `component: media-screen`, `teal` for any other, a
second screen of a kind the next free of these) and `apps` lists `screen` once, before `home`. For
one version the model also carries `screen: {entity, label}` (the first), so a knob not yet
flashed keeps one Screen app. Events on view `screen` name their screen with `@<sensor>`; a target
without it is for the first screen.
The values of view `screen` (`<room>/screen`), and the room's `launcher` values for its previews,
carry `screens: [{entity, state, paused, pausable, views, pages: [{id, label, icon}]}]`, one per model
screen in its order (`pausable` false when the sensor lacks it), and for one version `screen`, the
first one's values as amendment 24 had them (`pages` named `screens`): at most 8 pages, the six
known ids labelled in the knob's language (`strings.screen_<id>`), any other by the screen's label.
The strings `screen_running`, `screen_paused`, `screen_music_plays`, `screen_off`,
`screen_controls` and `screen_calendar` are the page's state lines. The knob shows a choice at once
and settles the wheel itself; the integration pushes the sensor's state as it changes (the Ramka's
own rotation included), and rebuilds the model when a screen appears, becomes unavailable or its
switch changes. Events: see the table above.

Limits: 12 shortcuts per list (24 in all), 16 Home entries, 6 light targets with 24 scenes each, 8 sources, 48
characters per label (a source name travels whole, for `select_source`; the knob cuts it for
display), a model of at most 32768 bytes as sent. Above 24576 bytes the integration warns; above
32768 it cuts scenes, then sources, until the model fits, and logs the cut once. Values are sent
only when they differ from the last ones the knob got.

## Troubleshooting

- **"Waiting for Home Assistant"** on the knob: the integration is not added for this knob, or it
  runs a release older than the knob's `hello` (the knob then waits after a reboot until the
  integration is reloaded).
- **"Assign the knob to an area in Home Assistant"**: the knob's device has no area; set one on
  the device page and the knob rebuilds for that room.
- **"Update the integration"**: install the release that pairs with the knob's firmware (table
  above).
- **A turn in Media moves the wrong player**: the area holds several players, or the player has no
  area. Choose the room's player on the settings card, or list it in `sensor.knob_home_rooms`.
- Debug logging: `logger: logs: custom_components.domosenso_knob: debug`.

## Development

```
uv sync
uv run pytest tests -q
```

The tests run on `pytest-homeassistant-custom-component` pinned to Home Assistant 2026.9.2, with
Pocket parity cases from the catalog's Pocket test cases.

`tools/knob_probe.py` talks protocol v1 to a unit over the ESPHome native API without Home
Assistant (an invented demo home, every event printed), for example the backlight duty sweep:

```
uv run tools/knob_probe.py --host <knob>.local --secrets <esphome dir>/secrets.yaml --duty-sweep 5,10,20
```

It reads the API key from the secrets file and never prints it. Its development mode
(`knob_set_screen` `duty:<per mille>`) is never sent by the integration.

## Licence

Apache License 2.0, the same as the Domosenso catalog. See [LICENSE](LICENSE).
