"""The protocol every piece of the knob uses (protocol version 1).

Pure Python: nothing here imports Home Assistant.
"""

DOMAIN = "domosenso_knob"

PROTOCOL_VERSION = 1

# What the firmware can draw. The integration cuts longer lists and labels and logs it.
MAX_CAROUSEL = 16
MAX_ACTIONS = 12
MAX_SCENES = 8
MAX_SOURCES = 8
MAX_LABEL = 48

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
        "confirm": "Confirm",
    },
    "de": {
        "apartment": "Wohnung", "media": "Medien", "light": "Licht", "scenes": "Szenen",
        "inputs": "Eingang", "playing": "Wiedergabe", "paused": "Pausiert", "idle": "Bereit",
        "off": "Aus", "on": "An", "unavailable": "Nicht verfügbar", "offline": "Offline",
        "confirm": "Bestätigen",
    },
    "pl": {
        "apartment": "Mieszkanie", "media": "Multimedia", "light": "Światło", "scenes": "Sceny",
        "inputs": "Wejście", "playing": "Odtwarzanie", "paused": "Wstrzymano", "idle": "Gotowy",
        "off": "Wył.", "on": "Wł.", "unavailable": "Niedostępny", "offline": "Offline",
        "confirm": "Potwierdź",
    },
}
