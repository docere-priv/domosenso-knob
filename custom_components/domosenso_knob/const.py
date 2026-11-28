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

# The knob's on-screen strings, sent in the model.
STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "apartment": "Apartment", "media": "Media", "light": "Light", "scenes": "Scenes",
        "inputs": "Input", "playing": "Playing", "paused": "Paused", "idle": "Idle",
        "off": "Off", "on": "On", "unavailable": "Unavailable", "offline": "Offline",
        "confirm": "Confirm", "standby": "Standby", "buffering": "Buffering",
    },
    "de": {
        "apartment": "Wohnung", "media": "Medien", "light": "Licht", "scenes": "Szenen",
        "inputs": "Eingang", "playing": "Wiedergabe", "paused": "Pausiert", "idle": "Bereit",
        "off": "Aus", "on": "An", "unavailable": "Nicht verfügbar", "offline": "Offline",
        "confirm": "Bestätigen", "standby": "Standby", "buffering": "Puffern",
    },
    "pl": {
        "apartment": "Mieszkanie", "media": "Multimedia", "light": "Światło", "scenes": "Sceny",
        "inputs": "Wejście", "playing": "Odtwarzanie", "paused": "Wstrzymano", "idle": "Gotowy",
        "off": "Wył.", "on": "Wł.", "unavailable": "Niedostępny", "offline": "Offline",
        "confirm": "Potwierdź", "standby": "Czuwanie", "buffering": "Buforowanie",
    },
}

# The config entry: the knob's device, and the settings kept in its options.
CONF_DEVICE_ID = "device_id"
CONF_ROOMS = "rooms"
OPT_DIM_AFTER = "dim_after_s"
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
HOME_VIEW = "overview"

# The frontend system data key of Pocket's home store (catalog, components/pocket).
POCKET_STORE_KEY = "domosenso-pocket-home"

# Pushes to the knob wait this long for more changes.
DEBOUNCE_S = 0.25

# The home inputs' rooms, rendered by the catalog's knob component into a template sensor:
# state = the number of rooms, attribute `rooms` = the rooms list (model.Snapshot.rooms's shape).
ROOMS_ENTITY = "sensor.knob_home_rooms"
ROOMS_ATTRIBUTE = "rooms"
