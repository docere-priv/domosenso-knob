# Domosenso Knob

A Home Assistant custom integration (`domosenso_knob`) that drives the Domosenso **knob**: a
handheld round controller (Guition JC3636K718C, ESP32-S3, 1.8" round touch display, rotary
encoder, LED ring) running fixed ESPHome firmware. The firmware knows kinds of view (overview,
media, light, quick actions); this integration tells it which rooms, players, lights, scenes and
quick actions the home has, and turns the knob's events into service calls. A new room needs no
firmware build.

The firmware is the `knob` component of the [Domosenso catalog](https://github.com/zerostorypoints/domosenso).
The protocol between the two is specified there as SPEC-058.

## Requirements

- Home Assistant 2026.9 or newer (Python 3.14.2 or newer, as Home Assistant's own floor).
- The ESPHome integration, with the knob adopted in it.
- The knob running the Domosenso knob firmware from the catalog component `knob`, whose project
  name is `domosenso.knob`. Firmware and integration pair by protocol version (v1 here); on a
  mismatch the knob shows "update the integration".

## Install

With HACS: add `https://github.com/docere-priv/domosenso-knob` as a custom repository of type
Integration, install **Domosenso Knob** and restart Home Assistant.

By hand: copy `custom_components/domosenso_knob/` into your Home Assistant configuration's
`custom_components/` directory and restart.

## Set up

1. Flash the knob with the firmware from the catalog component `knob` (see its README), and adopt
   the node in **Settings > Devices & services > ESPHome**.
2. **Allow the device to perform Home Assistant actions** is *not* needed, leave it off: Home
   Assistant's ESPHome integration passes the knob's `esphome.*` events without it, and Home
   Assistant calling the knob's own actions (`knob_set_model` and the others) never needs it.
3. Add the integration: **Settings > Devices & services > Add integration > Domosenso Knob**, and
   pick the knob from the list of ESPHome devices of the project `domosenso.knob`.

The integration then builds the model from your areas, media players, lights and scenes, and sends
it to the knob whenever it changes.

## Settings entities

Each knob gets these entities on its device (entity category `config`):

| entity | what | default |
|---|---|---|
| `number.<knob>_dim_after` | seconds without touch before the screen dims | 20 |
| `number.<knob>_dim_level` | backlight level when dimmed, 1-50 % (mapped onto a visible range) | 10 |
| `number.<knob>_active_brightness` | backlight level when active, 10-100 % | 40 |
| `number.<knob>_volume_step` | volume change per detent, 1-20 % | 1 |
| `number.<knob>_brightness_step` | brightness change per detent, 1-25 % | 5 |
| `select.<knob>_start_view` | the view shown on waking: last used, overview or a room's view | last used |

## Per-room settings

The rest of the knob's settings live in the integration's own storage
(`.storage/domosenso_knob.<entry_id>`), one entry per Home Assistant area plus the apartment's
quick actions and the radar link:

```json
{"areas": {"<area_id>": {"visible": true, "position": 0, "views": ["media", "light", "climate"],
                         "media_player": null, "scenes": null, "actions": []}},
 "home_actions": [], "radar": {"enabled": false, "entity_id": null}}
```

- `media_player: null` is the default player (the rooms sensor's, else the area's); `scenes: null`
  (or an empty list) is all the area's scenes in the default order. A chosen player that Home
  Assistant no longer has falls back to the default; a favourite scene that is gone is left out of
  the list, and only when all of them are gone are all the area's scenes used. A quick action or a
  radar sensor that is gone is not used. Each gone entity is warned about once in the log; the
  store keeps the choice for when it comes back.
- A quick action is `{entity_id, label, icon, confirm}`: one of your own `automation`, `script`,
  `scene`, `button` or `input_button` entities; an automation is started with
  `automation.trigger` and keeps its conditions. Up to 12 per list reach the knob.
- The radar link switches the knob's screen on when a presence sensor turns on and off when it
  turns off; an unavailable or unknown sensor never switches it off.

A settings card edits them over two websocket commands, for admins only:
`domosenso_knob/settings` `{entry_id}` returns the settings and the choices (areas and what each
has, players, scenes, the entities a quick action can start, presence sensors), and
`domosenso_knob/settings/update` `{entry_id, patch}` deep-merges a patch (objects merge, lists are
replaced, `null` puts a setting back to its default). The knob gets the change at once, or on its
next connect. The prototype's `text.<knob>_quick_actions` entity is moved into the store on the
first start and removed.

## Where the rooms come from

By default the rooms are your Home Assistant areas, in registry order, each with its first media
player and its light group or first light. If the optional template sensor `sensor.knob_home_rooms`
exists, the integration uses it instead: its attribute `rooms` lists the rooms in the order and with
the media players you choose. The Domosenso catalog's `knob` component renders this sensor from a
home's inputs; you can also define it yourself.

## Protocol

Protocol v1 is specified in the catalog as SPEC-058 ("The protocol, version 1"): four ESPHome
actions down (`knob_set_model`, `knob_set_values`, `knob_set_settings`, `knob_set_screen`), one
event up (`esphome.knob_input`). Limits: 16 carousel entries, 12 quick actions, 24 scenes and 8
sources per area, 48 characters per label (a source name travels whole, for `select_source`; the
knob cuts it for display), a model of at most 32768 bytes as sent. Above 24576 bytes the
integration warns; above 32768 it cuts scenes per area, then sources, until the model fits, and
logs the cut once.

### The menu's modes

The model also lists `modes` (`rooms`, `climate`, `media`, `lights`, minus those with nothing in
them), `climate_rooms` (the areas with a temperature, humidity or air sensor, outside last) and
`light_rooms`. The pseudo-area `_media` is the area whose player plays, else the last one the knob
used for media, else the first; it stays on the room it shows while that room plays. The last
media room is kept in memory only, so a restart of Home Assistant or a reload forgets it. The
`climate` view's `level` is the worst of the room's readings against climate-air's helpers
(`input_number.climate_air_<reading>_fair|poor` and `input_number.climate_air_<room>_temp_low|high`,
`humidity_low|high`), as Pocket judges them; `air_level` is the worst of the air readings alone
(what the knob's "Air" line says), and `levels` each air reading's own. Without helpers they are
null. A hidden area (not visible, or no views) is left out everywhere.

## Development

```
uv sync
uv run pytest
```

`tools/knob_probe.py` is a development helper for probing a unit (for example the backlight duty
sweep); the integration never sends its development modes.

## Licence

Apache License 2.0, the same as the Domosenso catalog. See [LICENSE](LICENSE).
