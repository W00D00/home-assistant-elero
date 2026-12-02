"""Elero state sensors: the raw state of each receiver."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
    SensorEntity,
)
from homeassistant.const import CONF_DEVICE_CLASS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from .const import (
    CONF_CHANNEL,
    CONF_SUBENTRY_ID,
    DEFAULT_ELERO_DEVICE_CLASS,
    cover_unique_id,
    entry_covers,
)
from .coordinator import EleroCoordinator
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
    from . import EleroConfigEntry

# Read-only entities; the coordinator polls the receivers.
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
    coordinator = entry.runtime_data.coordinator
    for options in entry_covers(entry):
        # The sensor belongs to the subentry and device of its cover.
        async_add_entities(
            [
                EleroStateSensor(
                    coordinator,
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


class EleroStateSensor(CoordinatorEntity[EleroCoordinator], SensorEntity):
    """The raw Elero state of a receiver, e.g. the ventilation position.

    The Home Assistant cover state only knows open, closed, opening and
    closing; this sensor shows the state the receiver reports.
    """

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = OPTIONS
    _attr_translation_key = "elero_state"

    def __init__(
        self,
        coordinator: EleroCoordinator,
        cover_name: str,
        channel: int,
        elero_device_class: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        transmitter = coordinator.transmitter
        self.channel = channel
        serial_number = transmitter.serial_number
        self._attr_unique_id = state_sensor_unique_id(serial_number, channel)
        self.entity_id = f"{SENSOR_DOMAIN}.{slugify(cover_name)}_elero_state"
        # Same device as the cover, so the name reads "<cover> Elero state".
        self._attr_device_info = cover_device_info(
            transmitter,
            cover_unique_id(serial_number, channel),
            cover_name,
            elero_device_class.capitalize(),
        )

    @property
    def available(self) -> bool:
        """Return True if the receiver answers."""
        return self.coordinator.channel_available(self.channel)

    @property
    def native_value(self) -> str | None:
        """Return the last reported state."""
        status = self.coordinator.status(self.channel)
        return STATE_OPTIONS.get(status) if status is not None else None

    async def async_update(self) -> None:
        """Poll only this receiver (homeassistant.update_entity)."""
        await self.coordinator.async_poll_channel(self.channel)
