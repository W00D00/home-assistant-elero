"""Constants for the Elero integration."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import voluptuous as vol

from homeassistant.components.cover import CoverDeviceClass, CoverEntityFeature
from homeassistant.const import CONF_NAME

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

DOMAIN = "elero"

# Default serial info, used to recognise the stick.
DEFAULT_BRAND = "elero"
DEFAULT_PRODUCT = "Transmitter Stick"
MANUFACTURER = "elero GmbH"
TRANSMITTER_MODEL = "Centero Transmitter Stick"

# Default serial connection details.
DEFAULT_BAUDRATE = 38400
DEFAULT_BYTESIZE = 8
DEFAULT_PARITY = "N"
DEFAULT_STOPBITS = 1

# Config keys (YAML and config entry data).
DEVICE_NAME = "Elero"

CONF_BAUDRATE = "baudrate"
CONF_BYTESIZE = "bytesize"
CONF_PARITY = "parity"
CONF_STOPBITS = "stopbits"
CONF_TRANSMITTER_SERIAL_NUMBER = "serial_number"
CONF_DEVICE_PATH = "device_path"
CONF_TRANSMITTERS = "transmitters"
CONF_REMOTE_TRANSMITTERS = "remote_transmitters"
CONF_REMOTE_TRANSMITTERS_ADDRESS = "address"
CONF_CONNECTION = "connection"
CONF_CHANNEL = "channel"
CONF_CHANNELS = "channels"
CONF_SUPPORTED_FEATURES = "supported_features"
CONF_COVERS = "covers"
CONF_GROUPS = "groups"
CONF_GROUP_ID = "id"
CONF_YAML_IMPORTED = "yaml_imported"
# Removed option (until 4.10.0), dropped by the 3.2 migration.
CONF_SCAN_INTERVAL = "scan_interval"
CONF_LIGHTS = "lights"
CONF_DIMMABLE = "dimmable"
# How long Dim up / Dim down hold the button of a dimmer (seconds).
CONF_DIM_HOLD_TIME = "dim_hold_time"
CONF_VENTILATION_POSITION = "ventilation_position"
CONF_INTERMEDIATE_POSITION = "intermediate_position"
CONF_TILT_STEP = "tilt_step"
CONF_TRAVEL_TIME_UP = "travel_time_up"
CONF_TRAVEL_TIME_DOWN = "travel_time_down"
CONF_TRAVEL_MIDPOINT = "travel_midpoint"
# Position at half of the travel time up; 0 = the same as travel_midpoint.
CONF_TRAVEL_MIDPOINT_UP = "travel_midpoint_up"
CONF_TRAVEL_LEARNING = "travel_learning"
# Top end position = closed (awnings: UP retracts the fabric).
CONF_INVERT_DIRECTION = "invert_direction"
# Last good full run measurements (seconds), kept for the learned travel times.
CONF_TRAVEL_SAMPLES_UP = "travel_samples_up"
CONF_TRAVEL_SAMPLES_DOWN = "travel_samples_down"

# Seconds between two state polls of all receivers of a transmitter. Every
# poll is a radio telegram to the receiver and its answer; the Elero radio is
# designed for a few telegrams per hour, so do not poll too often. Moving
# receivers are polled faster anyway.
# How often the receivers are polled. Not configurable (HA quality scale
# rule "appropriate-polling"); use homeassistant.update_entity in an
# automation to poll more often.
SCAN_INTERVAL_SECONDS = 60

# Cover position (%) shown for the programmed ventilation/tilting and
# intermediate positions of a receiver. The receiver only reports that it is
# in one of these positions, not where they are, so they are set per cover.
DEFAULT_VENTILATION_POSITION = 25
DEFAULT_INTERMEDIATE_POSITION = 75
MIN_PROGRAMMED_POSITION = 1
MAX_PROGRAMMED_POSITION = 99

# Tilt step (slat step): milliseconds between UP or DOWN and the STOP that
# follows it. The STOP is sent once the stick confirmed UP or DOWN, so the
# real movement is a bit longer.
DEFAULT_TILT_STEP = 20
MIN_TILT_STEP = 0
MAX_TILT_STEP = 10000
# Full travel time of a cover in seconds (0 = no position estimate).
DEFAULT_TRAVEL_TIME = 0
# Position (%) after half of the travel time; 50 = the cover moves evenly.
DEFAULT_TRAVEL_MIDPOINT = 50
DEFAULT_TRAVEL_MIDPOINT_UP = 0
# Learn the travel times from full runs started by Home Assistant.
DEFAULT_TRAVEL_LEARNING = True
# Off: top end position = open, the behaviour before 4.18.0.
DEFAULT_INVERT_DIRECTION = False
MIN_TRAVEL_TIME = 0
MAX_TRAVEL_TIME = 300
DEFAULT_DIM_HOLD_TIME = 1.0
MIN_DIM_HOLD_TIME = 0.1
MAX_DIM_HOLD_TIME = 5.0

# Entity service: a short UP or DOWN followed by STOP, e.g. to turn the
# slats of a venetian blind a little, like a short press on the remote.
SERVICE_TILT_STEP = "tilt_step"
ATTR_DIRECTION = "direction"
ATTR_DURATION = "duration"
DIRECTION_UP = "up"
DIRECTION_DOWN = "down"
TILT_STEP_SCHEMA = {
    vol.Required(ATTR_DIRECTION): vol.In([DIRECTION_UP, DIRECTION_DOWN]),
    vol.Optional(ATTR_DURATION): vol.All(
        vol.Coerce(int), vol.Range(min=MIN_TILT_STEP, max=MAX_TILT_STEP)
    ),
}

CONNECTION_SERIAL = "serial"
CONNECTION_REMOTE = "remote"

# Config subentry types. Version 1 stored covers and groups as subentries,
# version 2 in the entry options, version 3 again as subentries: every cover,
# group and light is a subentry with a device of its own, so the device page
# links to the subentry and its settings.
SUBENTRY_COVER = "cover"
SUBENTRY_GROUP = "group"
SUBENTRY_LIGHT = "light"

# Key of the subentry ID in the receiver dicts built from the subentries.
CONF_SUBENTRY_ID = "subentry_id"

# The transmitter supports 15 channels (channel 16 is buggy on the stick).
MIN_CHANNEL = 1
MAX_CHANNEL = 15

# Elero device classes (YAML values) mapped to HA cover device classes.
ELERO_COVER_DEVICE_CLASSES: dict[str, CoverDeviceClass] = {
    "awning": CoverDeviceClass.AWNING,
    "interior shading": CoverDeviceClass.SHADE,
    "roller shutter": CoverDeviceClass.SHUTTER,
    "rolling door": CoverDeviceClass.GARAGE,
    "venetian blind": CoverDeviceClass.BLIND,
}
DEFAULT_ELERO_DEVICE_CLASS = "roller shutter"

# Supported feature names (YAML values) mapped to HA cover features.
SUPPORTED_FEATURES: dict[str, CoverEntityFeature] = {
    "up": CoverEntityFeature.OPEN,
    "down": CoverEntityFeature.CLOSE,
    "stop": CoverEntityFeature.STOP,
    "set_position": CoverEntityFeature.SET_POSITION,
    "open_tilt": CoverEntityFeature.OPEN_TILT,
    "close_tilt": CoverEntityFeature.CLOSE_TILT,
    "stop_tilt": CoverEntityFeature.STOP_TILT,
    "set_tilt_position": CoverEntityFeature.SET_TILT_POSITION,
}
DEFAULT_SUPPORTED_FEATURES = ["up", "down", "stop"]

ATTR_ELERO_STATE = "elero_state"
ATTR_CHANNELS = "channels"


def channel_subentry_unique_id(channel: int) -> str:
    """Return the subentry unique ID of a cover or light.

    Covers and lights share it, so a channel is used only once.
    """
    return f"channel_{channel}"


def _receivers(entry: ConfigEntry, subentry_type: str) -> list[dict[str, Any]]:
    """Return the subentries of a type as dicts with name and subentry ID."""
    return [
        {**sub.data, CONF_NAME: sub.title, CONF_SUBENTRY_ID: sub.subentry_id}
        for sub in entry.subentries.values()
        if sub.subentry_type == subentry_type
    ]


def entry_covers(entry: ConfigEntry) -> list[dict[str, Any]]:
    """Return the covers of a transmitter, sorted by channel."""
    return sorted(
        _receivers(entry, SUBENTRY_COVER), key=lambda cover: cover[CONF_CHANNEL]
    )


def entry_groups(entry: ConfigEntry) -> list[dict[str, Any]]:
    """Return the Elero groups of a transmitter."""
    return _receivers(entry, SUBENTRY_GROUP)


def entry_lights(entry: ConfigEntry) -> list[dict[str, Any]]:
    """Return the lights of a transmitter, sorted by channel."""
    return sorted(
        _receivers(entry, SUBENTRY_LIGHT), key=lambda light: light[CONF_CHANNEL]
    )


def cover_unique_id(serial_number: str, channel: int) -> str:
    """Return the unique ID of a cover (the same as in version 3.x)."""
    return f"{serial_number}_{channel}"


# Buttons of each cover for its programmed positions (see button.py).
POSITION_BUTTON_KEYS = ("ventilation", "intermediate")


def button_unique_id(serial_number: str, channel: int, key: str) -> str:
    """Return the unique ID of a position button of a cover."""
    return f"{serial_number}_{channel}_{key}"


def light_unique_id(serial_number: str, channel: int) -> str:
    """Return the unique ID of a light (switching or dimming receiver)."""
    return f"{serial_number}_light_{channel}"


def light_model(dimmable: bool) -> str:
    """Return the device model of a light."""
    return "Elero dimmer" if dimmable else "Elero light"


def group_unique_id(serial_number: str, group_id: str) -> str:
    """Return the unique ID of an Elero group."""
    return f"{serial_number}_group_{group_id}"


def receiver_device_info(unique_id: str, name: str, model: str) -> dict[str, Any]:
    """Return the device of a cover or group.

    Each cover (receiver) and group is a device of its own, named like the
    cover, so Home Assistant shows the plain cover name. The identifier is
    the unique ID of the cover entity. The link to the transmitter device is
    set at setup (via_device_id), as the device info cannot name it by
    identifier in every supported Home Assistant version.
    """
    return {"identifiers": {(DOMAIN, unique_id)}, "name": name, "model": model}
