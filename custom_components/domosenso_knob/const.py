"""The protocol every piece of the knob uses (protocol version 1).

Pure Python: nothing here imports Home Assistant.
"""

DOMAIN = "domosenso_knob"

PROTOCOL_VERSION = 1

# What the firmware can draw. The integration cuts longer lists and labels and logs it.
MAX_CAROUSEL = 16
MAX_ACTIONS = 12
MAX_SCENES = 24
MAX_SOURCES = 8
MAX_LABEL = 48
MAX_CLIMATE_ROOMS = 16
MAX_LIGHT_ROOMS = 16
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

# The carousel entry that shows the whole apartment.
HOME_ID = "_home"
# The pseudo-area of the Media mode: the area whose player plays, else the last used, else the first.
MEDIA_ID = "_media"

# The menu's modes, in the menu's order; the model lists those with something in them.
MODES = ("rooms", "climate", "media", "lights")
# A room's views, in the order the knob shows them.
VIEWS = ("media", "light", "climate")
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

# The knob's on-screen strings, sent in the model.
STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "apartment": "Apartment", "media": "Media", "light": "Light", "scenes": "Scenes",
        "inputs": "Input", "playing": "Playing", "paused": "Paused", "idle": "Idle",
        "off": "Off", "on": "On", "unavailable": "Unavailable", "offline": "Offline",
        "confirm": "Confirm", "standby": "Standby", "buffering": "Buffering", "connecting": "Connecting…",
        "menu_rooms": "Rooms", "menu_climate": "Climate & air", "menu_media": "Media", "menu_lights": "Lights",
        "wheel_hint": "turn to choose · tap to select", "level_good": "Good", "level_fair": "Fair",
        "level_poor": "Poor", "state_playing": "Playing", "state_paused": "Paused", "state_idle": "Idle",
        "state_off": "Off", "humidity": "humidity", "air": "Air", "outside": "outside",
        # The level word after "Air" ("Air fair"): the knob does not change the case of UTF-8 text.
        "level_good_lc": "good", "level_fair_lc": "fair", "level_poor_lc": "poor",
    },
    "de": {
        "apartment": "Wohnung", "media": "Medien", "light": "Licht", "scenes": "Szenen",
        "inputs": "Eingang", "playing": "Wiedergabe", "paused": "Pausiert", "idle": "Bereit",
        "off": "Aus", "on": "An", "unavailable": "Nicht verfügbar", "offline": "Offline",
        "confirm": "Bestätigen", "standby": "Standby", "buffering": "Puffern", "connecting": "Verbinde…",
        "menu_rooms": "Räume", "menu_climate": "Klima & Luft", "menu_media": "Medien", "menu_lights": "Licht",
        "wheel_hint": "drehen zum Wählen · tippen zum Übernehmen", "level_good": "Gut", "level_fair": "Mäßig",
        "level_poor": "Schlecht", "state_playing": "Wiedergabe", "state_paused": "Pausiert", "state_idle": "Bereit",
        "state_off": "Aus", "humidity": "Luftfeuchte", "air": "Luft", "outside": "draußen",
        "level_good_lc": "gut", "level_fair_lc": "mäßig", "level_poor_lc": "schlecht",
    },
    "pl": {
        "apartment": "Mieszkanie", "media": "Multimedia", "light": "Światło", "scenes": "Sceny",
        "inputs": "Wejście", "playing": "Odtwarzanie", "paused": "Wstrzymano", "idle": "Gotowy",
        "off": "Wył.", "on": "Wł.", "unavailable": "Niedostępny", "offline": "Offline",
        "confirm": "Potwierdź", "standby": "Czuwanie", "buffering": "Buforowanie", "connecting": "Łączenie…",
        "menu_rooms": "Pokoje", "menu_climate": "Klimat i powietrze", "menu_media": "Multimedia",
        "menu_lights": "Światła", "wheel_hint": "obróć, aby wybrać · dotknij, aby zatwierdzić",
        "level_good": "Dobre", "level_fair": "Średnie", "level_poor": "Złe", "state_playing": "Odtwarzanie",
        "state_paused": "Wstrzymano", "state_idle": "Gotowy", "state_off": "Wył.",
        "humidity": "wilgotność", "air": "Powietrze", "outside": "na zewnątrz",
        "level_good_lc": "dobre", "level_fair_lc": "średnie", "level_poor_lc": "złe",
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

# The ESPHome device's `project:` name, as HA's ESPHome integration splits it into
# manufacturer and model.
PROJECT_MANUFACTURER = "domosenso"
PROJECT_MODEL = "knob"

# The start view options besides `<area>/<view>`, and the view sent with the overview.
START_LAST = "last"
# A start view that opens one of the menu's modes.
START_MODES = tuple(f"mode:{m}" for m in MODES)
HOME_VIEW = "overview"

# The frontend system data key of Pocket's home store (catalog, components/pocket).
POCKET_STORE_KEY = "domosenso-pocket-home"

# Pushes to the knob wait this long for more changes.
DEBOUNCE_S = 0.25

# The home inputs' rooms, rendered by the catalog's knob component into a template sensor:
# state = the number of rooms, attribute `rooms` = the rooms list (model.Snapshot.rooms's shape).
ROOMS_ENTITY = "sensor.knob_home_rooms"
ROOMS_ATTRIBUTE = "rooms"
