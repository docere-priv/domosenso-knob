"""The protocol every piece of the knob uses (protocol version 2: the knob's own room).

Pure Python: nothing here imports Home Assistant.
"""

DOMAIN = "domosenso_knob"

PROTOCOL_VERSION = 2

# What the firmware can draw. The integration cuts longer lists and labels and logs it.
# Shortcuts: the room's quick actions, then the apartment's, each list cut to MAX_ACTIONS.
MAX_ACTIONS = 12
MAX_SHORTCUTS = 24
# Home: the overview, then the other rooms.
MAX_HOME = 16
MAX_SCENES = 24  # per light target
# Light: the room's light, then its zones.
MAX_TARGETS = 6
MAX_SOURCES = 8
MAX_LABEL = 48
# The model the knob takes, in bytes of its JSON text as sent: above MAX_MODEL_BYTES the firmware
# refuses it, so the integration cuts scenes, then sources, until it fits; above MODEL_WARN_BYTES it
# warns.
MAX_MODEL_BYTES = 32768
MODEL_WARN_BYTES = 24576

# The event the knob fires, and the actions it exposes (called as esphome.<node>_<suffix>).
EVENT_INPUT = "esphome.knob_input"
ACTION_SET_MODEL = "knob_set_model"      # variable: model (JSON)
ACTION_SET_VALUES = "knob_set_values"    # variable: values (JSON)
ACTION_SET_SETTINGS = "knob_set_settings"  # variable: settings (JSON)
ACTION_SET_SCREEN = "knob_set_screen"    # variable: mode ("on" | "dim" | "off")
# The knob's kind on every Home Assistant connection (target: its protocol version as text; area
# and view empty): the integration sends model, settings and values again. HA's ESPHome
# integration keeps a knob with deep sleep available across a disconnect, so its entities alone do
# not show a reboot or a wake. Hellos this close together are one (the firmware's retries are 30 s
# apart).
KIND_HELLO = "hello"
# The knob's screen went off (target "off") or came back from off ("on"); also "off" right after a
# hello while it is off. Dimmed is not off.
KIND_SCREEN = "screen"
HELLO_DEBOUNCE_S = 2.0
# The radar link: a presence sensor flaps while someone sits still (one room's sensor changed 55
# times in 3 hours). Away means off this long: only an on after it wakes the screen, and the
# screen is switched off only once the sensor has stayed off this long.
RADAR_AWAY_S = 300

# Home's entry that shows the whole apartment.
HOME_ID = "_home"

# The launcher's apps the model lists, in the ring's order, those with something behind them. Room is
# a ring entry too (between Light and Screen), not listed here: the model says it by `room.climate`.
# The launcher's centre previews the highlighted app.
APPS = ("shortcuts", "media", "light", "screen", "home")
# A room's parts the per-area `views` setting can hide, in the order the knob shows them.
VIEWS = ("media", "light", "climate")
# A Hue scene's static attributes (Home Assistant's hue integration, v2): an ordinary scene has them,
# a smart scene (time of day, e.g. "Natural light") does not.
HUE_STATIC_SCENE_ATTRIBUTES = ("brightness", "speed", "is_dynamic")
# A Climate & air screen's readings: the values key -> the home inputs' (section, key).
CLIMATE_READINGS = {"temp": ("climate", "temperature"), "humidity": ("climate", "humidity"),
                    "score": ("air", "score"), "co2": ("air", "co2"), "pm2_5": ("air", "pm2_5"),
                    "voc": ("air", "voc"), "nox": ("air", "nox")}
# The same readings found by an area's sensors' device class (no device class gives a score or NOx).
CLIMATE_DEVICE_CLASSES = {"temperature": "temp", "humidity": "humidity", "carbon_dioxide": "co2",
                          "pm25": "pm2_5", "volatile_organic_compounds": "voc",
                          "volatile_organic_compounds_parts": "voc"}
# climate-air's threshold helpers (catalog components/climate-air, the ones the Ramka and Pocket read):
# the air limits per reading, `rising` (CO2, PM2.5, VOC, NOx: higher is worse) or `falling` (the
# score: lower is worse), and the comfort range per room (and `outside`).
AIR_LIMIT = "input_number.climate_air_{reading}_{bound}"  # bound: fair | poor
COMFORT_LIMIT = "input_number.climate_air_{room}_{bound}"  # bound: temp_low, temp_high, humidity_low, ...
AIR_FALLING = frozenset({"score"})
OUTSIDE_ROOM = "outside"

# The Screen app: a screen that offers the screen contract (catalog components/ramka: the Ramka's
# `sensor.<prefix>_screen` with `screen_contract: 1`, its scripts `script.<prefix>_screen_show`,
# `_pause`, `_resume`, `_view_step`). The view the knob shows it in, the contract version the
# integration speaks, the `action` target's prefix (`screen:<id>`), the screens the knob draws.
SCREEN_VIEW = "screen"
SCREEN_CONTRACT = 1
SCREEN_PREFIX = "screen:"
MAX_SCREENS = 8
# The contract's screen ids; the knob labels them from its own strings (`screen_<id>`). Any other
# state (off, controls, calendar) is not a screen the knob can drive.
SCREEN_IDS = ("climate", "air", "plants", "photos", "status", "music")
# The screens the knob drives, each its own app on the ring (SPEC-059 amendment 26): at most this many.
MAX_SCREEN_APPS = 3
# Each Screen app's colour (`tint`), chosen by the screen's `component`: the Ramka purple, the media
# screen pink, any other teal; a second screen of a kind takes the next free tint in this order.
SCREEN_TINTS = ("purple", "pink", "teal")
SCREEN_TINT_BY_COMPONENT = {"ramka": "purple", "media-screen": "pink"}
SCREEN_TINT_OTHER = "teal"
# The event target's screen suffix: `<what>@<sensor>` names the screen it is for.
SCREEN_AT = "@"
# The `screen` select's option before amendment 26 (auto, none or a sensor's id): read once, to
# turn it into `screens_off`.
SCREEN_AUTO = "auto"
SCREEN_NONE = "none"

# The knob's on-screen strings, sent in the model.
STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "apartment": "Apartment", "media": "Media", "light": "Light", "scenes": "Scenes",
        "inputs": "Input", "playing": "Playing", "paused": "Paused", "idle": "Idle",
        "off": "Off", "on": "On", "unavailable": "Unavailable", "offline": "Offline",
        "confirm": "Confirm", "standby": "Standby", "buffering": "Buffering", "connecting": "Connecting…",
        "app_shortcuts": "Shortcuts", "app_media": "Media", "app_light": "Light", "app_room": "Room",
        "app_home": "Home", "no_area": "Assign the knob to an area in Home Assistant",
        "wheel_hint": "turn to choose · tap to select", "level_good": "Good", "level_fair": "Fair",
        "level_poor": "Poor", "state_playing": "Playing", "state_paused": "Paused", "state_idle": "Idle",
        "state_off": "Off", "humidity": "humidity", "air": "Air", "outside": "outside",
        # The level word after "Air" ("Air fair"): the knob does not change the case of UTF-8 text.
        "level_good_lc": "good", "level_fair_lc": "fair", "level_poor_lc": "poor",
        # The Sound page's min · avg · max of the last 15 minutes.
        "sound_min": "min", "sound_avg": "avg", "sound_max": "max",
        # The screen when the battery is empty.
        "battery_empty": "Connect the charger",
        # The Light preview's zones line: the knob writes "<zones_on>: N" (no number before the noun,
        # which would need plurals).
        "zones_on": "zones on",
        # The Screen app: the state line, the screen's state outside its rotation, the screens' labels.
        "screen_running": "Rotation", "screen_paused": "Paused", "screen_music_plays": "Music while it plays",
        "screen_off": "Screen off", "screen_controls": "Shows its controls", "screen_calendar": "Shows the calendar",
        "screen_climate": "Climate", "screen_air": "Air", "screen_plants": "Plants", "screen_photos": "Photos",
        "screen_status": "Status", "screen_music": "Music",
    },
    "de": {
        "apartment": "Wohnung", "media": "Medien", "light": "Licht", "scenes": "Szenen",
        "inputs": "Eingang", "playing": "Wiedergabe", "paused": "Pausiert", "idle": "Bereit",
        "off": "Aus", "on": "An", "unavailable": "Nicht verfügbar", "offline": "Offline",
        "confirm": "Bestätigen", "standby": "Standby", "buffering": "Puffern", "connecting": "Verbinde…",
        "app_shortcuts": "Kurzbefehle", "app_media": "Medien", "app_light": "Licht", "app_room": "Raum",
        "app_home": "Wohnung", "no_area": "Den Knopf in Home Assistant einem Bereich zuweisen",
        "wheel_hint": "drehen zum Wählen · tippen zum Übernehmen", "level_good": "Gut", "level_fair": "Mäßig",
        "level_poor": "Schlecht", "state_playing": "Wiedergabe", "state_paused": "Pausiert", "state_idle": "Bereit",
        "state_off": "Aus", "humidity": "Luftfeuchte", "air": "Luft", "outside": "draußen",
        "level_good_lc": "gut", "level_fair_lc": "mäßig", "level_poor_lc": "schlecht",
        "sound_min": "min", "sound_avg": "Ø", "sound_max": "max",
        # The screen when the battery is empty.
        "battery_empty": "Ladegerät anschließen",
        "zones_on": "Zonen an",
        "screen_running": "Rotation", "screen_paused": "Pausiert", "screen_music_plays": "Musik, solange sie läuft",
        "screen_off": "Bildschirm aus", "screen_controls": "Zeigt die Steuerung", "screen_calendar": "Zeigt den Kalender",
        "screen_climate": "Klima", "screen_air": "Luft", "screen_plants": "Pflanzen", "screen_photos": "Fotos",
        "screen_status": "Status", "screen_music": "Musik",
    },
    "pl": {
        "apartment": "Mieszkanie", "media": "Multimedia", "light": "Światło", "scenes": "Sceny",
        "inputs": "Wejście", "playing": "Odtwarzanie", "paused": "Wstrzymano", "idle": "Gotowy",
        "off": "Wył.", "on": "Wł.", "unavailable": "Niedostępny", "offline": "Offline",
        "confirm": "Potwierdź", "standby": "Czuwanie", "buffering": "Buforowanie", "connecting": "Łączenie…",
        "app_shortcuts": "Skróty", "app_media": "Multimedia", "app_light": "Światło", "app_room": "Pokój",
        "app_home": "Mieszkanie", "no_area": "Przypisz knob do obszaru w Home Assistant",
        "wheel_hint": "obróć, aby wybrać · dotknij, aby zatwierdzić",
        "level_good": "Dobre", "level_fair": "Średnie", "level_poor": "Złe", "state_playing": "Odtwarzanie",
        "state_paused": "Wstrzymano", "state_idle": "Gotowy", "state_off": "Wył.",
        "humidity": "wilgotność", "air": "Powietrze", "outside": "na zewnątrz",
        "level_good_lc": "dobre", "level_fair_lc": "średnie", "level_poor_lc": "złe",
        "sound_min": "min", "sound_avg": "śr.", "sound_max": "maks.",
        # The screen when the battery is empty.
        "battery_empty": "Podłącz ładowarkę",
        "zones_on": "strefy wł.",
        "screen_running": "Rotacja", "screen_paused": "Wstrzymano", "screen_music_plays": "Muzyka, dopóki gra",
        "screen_off": "Ekran wył.", "screen_controls": "Pokazuje sterowanie", "screen_calendar": "Pokazuje kalendarz",
        "screen_climate": "Klimat", "screen_air": "Powietrze", "screen_plants": "Rośliny", "screen_photos": "Zdjęcia",
        "screen_status": "Status", "screen_music": "Muzyka",
    },
}

# The config entry: the knob's device, and the settings kept in its options.
CONF_DEVICE_ID = "device_id"
CONF_ROOMS = "rooms"
OPT_DIM_AFTER = "dim_after_s"
# Seconds without a touch or turn before the screen goes off (0: never). At or below dim_after_s the
# firmware goes straight to off.
OPT_OFF_AFTER = "off_after_s"
# Minutes without use before the knob switches its Wi-Fi off (0: never); it reconnects on wake.
OPT_WIFI_OFF_AFTER = "wifi_off_after_min"
OPT_DIM_LEVEL = "dim_level"
OPT_ACTIVE_LEVEL = "active_level"
OPT_VOLUME_STEP = "volume_step"
OPT_BRIGHTNESS_STEP = "brightness_step"
OPT_START_VIEW = "start_view"
OPT_ACTIONS = "actions"
# Before amendment 26, the one screen the knob drove: SCREEN_AUTO, SCREEN_NONE or a sensor's entity
# id. Migrated once into OPT_SCREENS_OFF and removed.
OPT_SCREEN = "screen"
# The screens switched off (their sensors' entity ids): every other screen found is on.
OPT_SCREENS_OFF = "screens_off"

# The ESPHome device's `project:` name, as HA's ESPHome integration splits it into
# manufacturer and model.
PROJECT_MANUFACTURER = "domosenso"
PROJECT_MODEL = "knob"

# The start view after a wake: the last used, the launcher, or an app (`app:room`: the Room app, a
# ring entry while the room has Climate & air readings; `app:screen:<sensor>`: that screen's app;
# `app:screen`, stored before amendment 26: the first Screen app). Any other stored value (v1's
# `_home`, `mode:*`, `<area>/<view>`) reads as START_LAST.
START_LAST = "last"
START_LAUNCHER = "launcher"
START_APPS = tuple(f"app:{a}" for a in ("shortcuts", "media", "light", "room", "screen", "home"))
START_VIEWS = (START_LAST, START_LAUNCHER, *START_APPS)
START_SCREEN_PREFIX = "app:screen:"
# The view sent with the overview, and the room's launcher view.
HOME_VIEW = "overview"
LAUNCHER_VIEW = "launcher"

# The frontend system data key of Pocket's home store (catalog, components/pocket).
POCKET_STORE_KEY = "domosenso-pocket-home"

# Pushes to the knob wait this long for more changes.
DEBOUNCE_S = 0.25

# The room's sound level (catalog, components/audio-sensor): its boards are ESPHome devices whose
# `project:` (domosenso.audio-sensor, domosenso.audio-sensor-pdm) HA's ESPHome integration splits
# into manufacturer and model; the Sound level sensor (dBFS) by its firmware name, else by the end
# of its ESPHome unique id; the per-board SPL offset (dBFS -> dB SPL) is a template sensor
# `sensor.<prefix>_spl_offset` with the attributes component and area. The hostname is
# `audio-sensor-<room>`, and <prefix> defaults to <room> with "_".
AUDIO_MANUFACTURER = "domosenso"
AUDIO_MODELS = ("audio-sensor", "audio-sensor-pdm")
AUDIO_LEVEL_NAME = "Sound level"
AUDIO_LEVEL_UNIQUE_SUFFIX = "-sensor-sound_level"
AUDIO_NODE_PREFIX = "audio-sensor-"
AUDIO_COMPONENT = "audio-sensor"
AUDIO_OFFSET = "sensor.{prefix}_spl_offset"
SOUND_VIEW = "sound"
# The sound view's min, avg and max: the level's samples of the last 15 minutes, rolling.
SOUND_WINDOW_S = 15 * 60
# The sound view follows each level change, at most twice a second.
SOUND_PUSH_S = 0.5

# The home inputs' rooms, rendered by the catalog's knob component into a template sensor:
# state = the number of rooms, attribute `rooms` = the rooms list (model.Snapshot.rooms's shape).
ROOMS_ENTITY = "sensor.knob_home_rooms"
ROOMS_ATTRIBUTE = "rooms"
