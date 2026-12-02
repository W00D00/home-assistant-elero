"""Elero state sensors: the raw state of each receiver."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
    SensorEntity,
)
from homeassistant.const import CONF_DEVICE_CLASS, CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import slugify

from .const import (
    CONF_CHANNEL,
    CONF_SUBENTRY_ID,
    DEFAULT_ELERO_DEVICE_CLASS,
    cover_unique_id,
    entry_covers,
    signal_elero_state,
)
from .cover import cover_device_info
from .transmitter import (
    INFO_BLOCKING,
    INFO_BOTTOM_POS_STOP_WICH_INT_POS,
    INFO_BOTTOM_POSITION_STOP,
    INFO_INTERMEDIATE_POSITION_STOP,
    INFO_MOVING_DOWN,
    INFO_MOVING_UP,
    INFO_NO_INFORMATION,
    INFO_OVERHEATED,
    INFO_START_TO_MOVE_DOWN,
    INFO_START_TO_MOVE_UP,
    INFO_STOPPED_IN_UNDEFINED_POSITION,
    INFO_SWITCHING_DEVICE_SWITCHED_OFF,
    INFO_SWITCHING_DEVICE_SWITCHED_ON,
    INFO_TILT_VENTILATION_POS_STOP,
    INFO_TIMEOUT,
    INFO_TOP_POS_STOP_WICH_TILT_POS,
    INFO_TOP_POSITION_STOP,
)

if TYPE_CHECKING:
    from . import EleroConfigEntry, EleroRuntimeData

# Read-only entities; the covers poll the receivers.
PARALLEL_UPDATES = 0

# Raw Elero state -> sensor option (translated in the translation files).
STATE_OPTIONS: dict[str, str] = {
    INFO_TOP_POSITION_STOP: "top",
    INFO_BOTTOM_POSITION_STOP: "bottom",
    INFO_INTERMEDIATE_POSITION_STOP: "intermediate",
    INFO_TILT_VENTILATION_POS_STOP: "ventilation",
    INFO_TOP_POS_STOP_WICH_TILT_POS: "top_tilt",
    INFO_BOTTOM_POS_STOP_WICH_INT_POS: "bottom_intermediate",
    INFO_START_TO_MOVE_UP: "moving_up",
    INFO_MOVING_UP: "moving_up",
    INFO_START_TO_MOVE_DOWN: "moving_down",
    INFO_MOVING_DOWN: "moving_down",
    INFO_STOPPED_IN_UNDEFINED_POSITION: "stopped",
    INFO_BLOCKING: "blocking",
    INFO_OVERHEATED: "overheated",
    INFO_TIMEOUT: "timeout",
    INFO_SWITCHING_DEVICE_SWITCHED_ON: "switched_on",
    INFO_SWITCHING_DEVICE_SWITCHED_OFF: "switched_off",
    INFO_NO_INFORMATION: "no_information",
}
OPTIONS = list(dict.fromkeys(STATE_OPTIONS.values()))


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EleroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up one Elero state sensor per cover."""
    runtime = entry.runtime_data
    for options in entry_covers(entry):
        # The sensor belongs to the subentry and device of its cover.
        async_add_entities(
            [
                EleroStateSensor(
                    runtime,
                    options[CONF_NAME],
                    options[CONF_CHANNEL],
                    options.get(CONF_DEVICE_CLASS, DEFAULT_ELERO_DEVICE_CLASS),
                )
            ],
            config_subentry_id=options[CONF_SUBENTRY_ID],
        )


def state_sensor_unique_id(serial_number: str, channel: int) -> str:
    """Return the unique ID of the state sensor of a channel."""
    return f"{serial_number}_{channel}_elero_state"


class EleroStateSensor(SensorEntity):
    """The raw Elero state of a receiver, e.g. the ventilation position.

    The Home Assistant cover state only knows open, closed, opening and
    closing; this sensor shows the state the receiver reports.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = OPTIONS
    _attr_translation_key = "elero_state"

    def __init__(
        self,
        runtime: EleroRuntimeData,
        cover_name: str,
        channel: int,
        elero_device_class: str,
    ) -> None:
        """Initialize the sensor."""
        transmitter = runtime.transmitter
        self._runtime = runtime
        self.channel = channel
        self._serial_number = transmitter.serial_number
        self._attr_unique_id = state_sensor_unique_id(self._serial_number, channel)
        self.entity_id = f"{SENSOR_DOMAIN}.{slugify(cover_name)}_elero_state"
        # Same device as the cover, so the name reads "<cover> Elero state".
        self._attr_device_info = cover_device_info(
            transmitter,
            cover_unique_id(self._serial_number, channel),
            cover_name,
            elero_device_class.capitalize(),
        )
        self._attr_available = False

    async def async_added_to_hass(self) -> None:
        """Follow the state reports of the cover on the same channel."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_elero_state(self._serial_number, self.channel),
                self._async_update_state,
            )
        )
        # The cover may have answered before this sensor was added.
        if (cover := self._runtime.covers.get(self.channel)) is not None:
            self._async_update_state(cover.elero_state, cover.available)

    @callback
    def _async_update_state(self, elero_state: str | None, available: bool) -> None:
        """Take over a new state of the receiver."""
        self._attr_available = available
        if elero_state is not None:
            self._attr_native_value = STATE_OPTIONS.get(elero_state)
        self.async_write_ha_state()
