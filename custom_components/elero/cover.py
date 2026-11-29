"""Support for Elero cover components."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import voluptuous as vol

from homeassistant.components.cover import (
    ATTR_POSITION,
    ATTR_TILT_POSITION,
    PLATFORM_SCHEMA as COVER_PLATFORM_SCHEMA,
    CoverEntity,
    CoverEntityFeature,
)
from homeassistant.const import (
    CONF_COVERS,
    CONF_DEVICE_CLASS,
    CONF_NAME,
    EVENT_STATE_CHANGED,
    MAJOR_VERSION,
    MINOR_VERSION,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    ATTR_CHANNELS,
    ATTR_ELERO_STATE,
    CONF_CHANNEL,
    CONF_CHANNELS,
    CONF_SUPPORTED_FEATURES,
    CONF_TRANSMITTER_SERIAL_NUMBER,
    DEFAULT_ELERO_DEVICE_CLASS,
    DOMAIN,
    ELERO_COVER_DEVICE_CLASSES,
    MANUFACTURER,
    MAX_CHANNEL,
    MIN_CHANNEL,
    SUBENTRY_COVER,
    SUBENTRY_GROUP,
    SUPPORTED_FEATURES,
)
from .transmitter import (
    INFO_BLOCKING,
    INFO_BOTTOM_POS_STOP_WICH_INT_POS,
    INFO_BOTTOM_POSITION_STOP,
    INFO_INTERMEDIATE_POSITION_STOP,
    INFO_MOVING_DOWN,
    INFO_MOVING_UP,
    INFO_OVERHEATED,
    INFO_START_TO_MOVE_DOWN,
    INFO_START_TO_MOVE_UP,
    INFO_STOPPED_IN_UNDEFINED_POSITION,
    INFO_TILT_VENTILATION_POS_STOP,
    INFO_TIMEOUT,
    INFO_TOP_POS_STOP_WICH_TILT_POS,
    INFO_TOP_POSITION_STOP,
    PAYLOAD_DOWN,
    PAYLOAD_INTERMEDIATE_POS,
    PAYLOAD_STOP,
    PAYLOAD_UP,
    PAYLOAD_VENTILATION_POS_TILTING,
    EleroError,
    EleroTransmitter,
)

if TYPE_CHECKING:
    from . import EleroConfigEntry

_LOGGER = logging.getLogger(__name__)

# All covers share one serial line; the transmitter serialises access anyway.
PARALLEL_UPDATES = 1

# Position slider values.
POSITION_CLOSED = 0
POSITION_TILT_VENTILATION = 25
POSITION_UNDEFINED = 50
POSITION_INTERMEDIATE = 75
POSITION_OPEN = 100

# Elero state -> (closed, opening, closing, position, tilt position).
# None as position means "unknown".
STATE_MAP: dict[str, tuple[bool | None, bool, bool, int | None, int | None]] = {
    INFO_TOP_POSITION_STOP: (False, False, False, POSITION_OPEN, POSITION_UNDEFINED),
    INFO_BOTTOM_POSITION_STOP: (
        True,
        False,
        False,
        POSITION_CLOSED,
        POSITION_UNDEFINED,
    ),
    INFO_INTERMEDIATE_POSITION_STOP: (
        False,
        False,
        False,
        POSITION_INTERMEDIATE,
        POSITION_INTERMEDIATE,
    ),
    INFO_TILT_VENTILATION_POS_STOP: (
        False,
        False,
        False,
        POSITION_TILT_VENTILATION,
        POSITION_TILT_VENTILATION,
    ),
    INFO_START_TO_MOVE_UP: (False, True, False, POSITION_UNDEFINED, POSITION_UNDEFINED),
    INFO_MOVING_UP: (False, True, False, POSITION_UNDEFINED, POSITION_UNDEFINED),
    INFO_START_TO_MOVE_DOWN: (
        False,
        False,
        True,
        POSITION_UNDEFINED,
        POSITION_UNDEFINED,
    ),
    INFO_MOVING_DOWN: (False, False, True, POSITION_UNDEFINED, POSITION_UNDEFINED),
    INFO_STOPPED_IN_UNDEFINED_POSITION: (
        False,
        False,
        False,
        POSITION_UNDEFINED,
        POSITION_UNDEFINED,
    ),
    INFO_TOP_POS_STOP_WICH_TILT_POS: (
        False,
        False,
        False,
        POSITION_TILT_VENTILATION,
        POSITION_TILT_VENTILATION,
    ),
    INFO_BOTTOM_POS_STOP_WICH_INT_POS: (
        True,
        False,
        False,
        POSITION_INTERMEDIATE,
        POSITION_INTERMEDIATE,
    ),
}

ERROR_STATES = (INFO_BLOCKING, INFO_OVERHEATED, INFO_TIMEOUT)

# Optimistic state after a command:
# payload -> (closed, opening, closing, position, tilt position).
COMMAND_STATE: dict[int, tuple[bool | None, bool, bool, int | None, int | None]] = {
    PAYLOAD_UP: (False, True, False, POSITION_OPEN, POSITION_UNDEFINED),
    PAYLOAD_DOWN: (False, False, True, POSITION_CLOSED, POSITION_UNDEFINED),
    PAYLOAD_STOP: (False, False, False, POSITION_UNDEFINED, POSITION_UNDEFINED),
    PAYLOAD_INTERMEDIATE_POS: (
        False,
        False,
        False,
        POSITION_INTERMEDIATE,
        POSITION_INTERMEDIATE,
    ),
    PAYLOAD_VENTILATION_POS_TILTING: (
        False,
        False,
        False,
        POSITION_TILT_VENTILATION,
        POSITION_TILT_VENTILATION,
    ),
}

ELERO_COVER_DEVICE_CLASSES_SCHEMA = vol.All(
    vol.Lower, vol.In(ELERO_COVER_DEVICE_CLASSES)
)
SUPPORTED_FEATURES_SCHEMA = vol.All(cv.ensure_list, [vol.In(SUPPORTED_FEATURES)])
CHANNEL_NUMBERS_SCHEMA = vol.All(
    vol.Coerce(int), vol.Range(min=MIN_CHANNEL, max=MAX_CHANNEL)
)

# Legacy YAML cover configuration; it is imported into config subentries.
COVER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_CHANNEL): CHANNEL_NUMBERS_SCHEMA,
        vol.Required(CONF_DEVICE_CLASS): ELERO_COVER_DEVICE_CLASSES_SCHEMA,
        vol.Required(CONF_NAME): cv.string,
        vol.Required(CONF_SUPPORTED_FEATURES): SUPPORTED_FEATURES_SCHEMA,
        vol.Required(CONF_TRANSMITTER_SERIAL_NUMBER): cv.string,
    }
)

PLATFORM_SCHEMA = COVER_PLATFORM_SCHEMA.extend(
    {vol.Required(CONF_COVERS): vol.Schema({cv.slug: COVER_SCHEMA})}
)


def via_device(hub_device_id: str, serial_number: str) -> dict[str, Any]:
    """Return the DeviceInfo keys linking a device to the transmitter.

    Home Assistant 2026.8 replaced `via_device` (identifier tuple) with
    `via_device_id` (device registry ID).
    """
    if (MAJOR_VERSION, MINOR_VERSION) >= (2026, 8):
        return {"via_device_id": hub_device_id}
    return {"via_device": (DOMAIN, serial_number)}


def features_from_names(names: list[str]) -> CoverEntityFeature:
    """Return the HA feature flags for a list of Elero feature names."""
    features = CoverEntityFeature(0)
    for name in names:
        features |= SUPPORTED_FEATURES[name]
    return features


def position_to_payload(position: int) -> int:
    """Map a slider position to the closest Elero command.

    0 = down, 25 = ventilation/tilt, 75 = intermediate, 100 = up.
    """
    if position <= 12:
        return PAYLOAD_DOWN
    if position <= 50:
        return PAYLOAD_VENTILATION_POS_TILTING
    if position <= 87:
        return PAYLOAD_INTERMEDIATE_POS
    return PAYLOAD_UP


def tilt_to_payload(tilt_position: int) -> int:
    """Map a tilt slider position to an Elero command."""
    if tilt_position <= 50:
        return PAYLOAD_VENTILATION_POS_TILTING
    return PAYLOAD_INTERMEDIATE_POS


async def async_setup_platform(
    hass: HomeAssistant,
    config: dict[str, Any],
    async_add_entities: Any,
    discovery_info: Any = None,
) -> None:
    """Handle the legacy YAML platform.

    The configuration is imported into the config entry by the integration
    setup (see __init__.py); no entities are created here.
    """
    _LOGGER.warning(
        "Configuring Elero covers in YAML is deprecated; the configuration has "
        "been imported. Please remove 'platform: elero' from your cover config"
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EleroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Elero covers of a transmitter."""
    runtime = entry.runtime_data
    transmitter = runtime.transmitter

    for subentry in entry.subentries.values():
        if subentry.subentry_type != SUBENTRY_COVER:
            continue
        cover = EleroCover(
            transmitter,
            runtime.hub_device_id,
            name=subentry.title,
            channel=subentry.data[CONF_CHANNEL],
            elero_device_class=subentry.data.get(
                CONF_DEVICE_CLASS, DEFAULT_ELERO_DEVICE_CLASS
            ),
            supported_features=subentry.data[CONF_SUPPORTED_FEATURES],
        )
        runtime.covers[cover.channel] = cover
        async_add_entities([cover], config_subentry_id=subentry.subentry_id)

    for subentry in entry.subentries.values():
        if subentry.subentry_type != SUBENTRY_GROUP:
            continue
        members = [
            runtime.covers[channel]
            for channel in subentry.data[CONF_CHANNELS]
            if channel in runtime.covers
        ]
        if not members:
            _LOGGER.warning("Elero group '%s' has no configured covers", subentry.title)
            continue
        async_add_entities(
            [
                EleroGroupCover(
                    transmitter,
                    runtime.hub_device_id,
                    name=subentry.title,
                    group_id=subentry.subentry_id,
                    members=members,
                    supported_features=subentry.data[CONF_SUPPORTED_FEATURES],
                )
            ],
            config_subentry_id=subentry.subentry_id,
        )


class EleroCover(CoverEntity):
    """Representation of an Elero cover on one transmitter channel."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = True

    def __init__(
        self,
        transmitter: EleroTransmitter,
        hub_device_id: str,
        name: str,
        channel: int,
        elero_device_class: str,
        supported_features: list[str],
    ) -> None:
        """Initialize the cover."""
        self._transmitter = transmitter
        self.channel = channel
        serial_number = transmitter.serial_number
        # Keep the legacy unique ID so existing entities are taken over.
        self._attr_unique_id = f"{serial_number}_{channel}"
        self._attr_device_class = ELERO_COVER_DEVICE_CLASSES[elero_device_class]
        self._attr_supported_features = features_from_names(supported_features)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._attr_unique_id)},
            name=name,
            manufacturer=MANUFACTURER,
            model=elero_device_class.capitalize(),
            **via_device(hub_device_id, serial_number),
        )
        transmitter.register_channel(channel, self.response_handler)
        self._reachable = True
        self._attr_extra_state_attributes = {ATTR_CHANNELS: [channel]}
        self._elero_state: str | None = None
        # CoverEntity has no defaults for these; the state is written before
        # the first response of the receiver arrives.
        self._set_unknown()

    async def async_added_to_hass(self) -> None:
        """Poll the initial state in the background.

        Not done with update_before_add, as polling all channels of a slow
        stick would delay the platform setup.
        """
        self._async_drop_duplicate_name()
        self.async_schedule_update_ha_state(force_refresh=True)

    @callback
    def _async_drop_duplicate_name(self) -> None:
        """Drop an entity name that repeats the device name.

        The YAML import uses the custom name of a legacy entity as device name.
        The entity name would be appended to it ("<name> <name>"). An entity
        without a name of its own cannot have an area of its own either, so
        the area moves to the device.
        """
        entry = self.registry_entry
        device = self.device_entry
        if entry is None or device is None or not entry.name:
            return
        if entry.name != (device.name_by_user or device.name):
            return
        if entry.area_id and not device.area_id:
            dr.async_get(self.hass).async_update_device(
                device.id, area_id=entry.area_id
            )
        er.async_get(self.hass).async_update_entity(
            entry.entity_id, name=None, area_id=None
        )

    async def async_will_remove_from_hass(self) -> None:
        """Unregister the channel callback."""
        self._transmitter.unregister_channel(self.channel)

    @property
    def elero_state(self) -> str | None:
        """Return the last raw Elero state."""
        return self._elero_state

    @property
    def available(self) -> bool:
        """Return True if the channel is taught and the receiver answers."""
        return (
            self._reachable
            and self._transmitter.connected
            and self.channel in self._transmitter.learned_channels
        )

    def update(self) -> None:
        """Poll the state of the receiver."""
        try:
            if not self._transmitter.learned_channels:
                # The check at connect failed, e.g. the stick was busy.
                self._transmitter.check()
            self._transmitter.info(self.channel)
        except EleroError as err:
            if self._reachable:
                _LOGGER.warning("%s", err)
            self._reachable = False
        else:
            self._reachable = True

    def _send(self, payload: int) -> None:
        """Apply the optimistic state and send a command.

        The optimistic state is set first, so the real response of the
        receiver (dispatched during send) wins.
        """
        self.apply_command_state(payload)
        try:
            self._transmitter.send([self.channel], payload)
        except EleroError as err:
            self.mark_unreachable()
            self.schedule_update_ha_state()
            raise HomeAssistantError(str(err)) from err

    def mark_unreachable(self) -> None:
        """Mark the receiver as not answering until the next successful poll."""
        self._reachable = False

    def apply_command_state(self, payload: int) -> None:
        """Set the optimistic state after a command."""
        self._set_state(COMMAND_STATE[payload])

    def _set_state(
        self, state: tuple[bool | None, bool, bool, int | None, int | None]
    ) -> None:
        closed, opening, closing, position, tilt = state
        self._attr_is_closed = closed
        self._attr_is_opening = opening
        self._attr_is_closing = closing
        self._attr_current_cover_position = position
        self._attr_current_cover_tilt_position = tilt

    def _set_unknown(self) -> None:
        self._attr_is_closed = None
        self._attr_is_opening = False
        self._attr_is_closing = False
        self._attr_current_cover_position = None
        self._attr_current_cover_tilt_position = None

    def open_cover(self, **kwargs: Any) -> None:
        """Open the cover."""
        self._send(PAYLOAD_UP)

    def close_cover(self, **kwargs: Any) -> None:
        """Close the cover."""
        self._send(PAYLOAD_DOWN)

    def stop_cover(self, **kwargs: Any) -> None:
        """Stop the cover."""
        self._send(PAYLOAD_STOP)

    def set_cover_position(self, **kwargs: Any) -> None:
        """Move the cover to the closest Elero position."""
        self._send(position_to_payload(kwargs[ATTR_POSITION]))

    def open_cover_tilt(self, **kwargs: Any) -> None:
        """Move into the intermediate position."""
        self._send(PAYLOAD_INTERMEDIATE_POS)

    def close_cover_tilt(self, **kwargs: Any) -> None:
        """Move into the ventilation/tilting position."""
        self._send(PAYLOAD_VENTILATION_POS_TILTING)

    def stop_cover_tilt(self, **kwargs: Any) -> None:
        """Stop the cover."""
        self._send(PAYLOAD_STOP)

    def set_cover_tilt_position(self, **kwargs: Any) -> None:
        """Move the cover tilt to the closest Elero position."""
        self._send(tilt_to_payload(kwargs[ATTR_TILT_POSITION]))

    def response_handler(self, response: dict[str, Any]) -> None:
        """Handle a response of the transmitter for this channel.

        Called from the executor thread that sent the command.
        """
        status = response["status"]
        self._elero_state = status
        self._attr_extra_state_attributes = {
            ATTR_CHANNELS: [self.channel],
            ATTR_ELERO_STATE: status,
        }
        if status in STATE_MAP:
            self._set_state(STATE_MAP[status])
        else:
            self._set_unknown()
            if status in ERROR_STATES:
                _LOGGER.error(
                    "Transmitter '%s' ch %s: error response '%s'",
                    self._transmitter.serial_number,
                    self.channel,
                    status,
                )
        # Responses to group commands arrive outside of this entity's update.
        if self.hass is not None and self.entity_id is not None:
            self.schedule_update_ha_state()


class EleroGroupCover(CoverEntity):
    """Several Elero channels controlled with one radio telegram.

    Uses the channel bit mask of the "Easy Send" command, so all members move
    at the same time instead of one after another. The state is derived from
    the member covers.
    """

    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = False

    def __init__(
        self,
        transmitter: EleroTransmitter,
        hub_device_id: str,
        name: str,
        group_id: str,
        members: list[EleroCover],
        supported_features: list[str],
    ) -> None:
        """Initialize the group."""
        self._transmitter = transmitter
        self._members = members
        self.channels = sorted(member.channel for member in members)
        serial_number = transmitter.serial_number
        self._attr_unique_id = f"{serial_number}_group_{group_id}"
        self._attr_supported_features = features_from_names(supported_features)
        device_classes = {member.device_class for member in members}
        self._attr_device_class = (
            device_classes.pop() if len(device_classes) == 1 else None
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._attr_unique_id)},
            name=name,
            manufacturer=MANUFACTURER,
            model="Group",
            **via_device(hub_device_id, serial_number),
        )
        self._attr_extra_state_attributes = {ATTR_CHANNELS: self.channels}
        self._attr_is_closed = None
        self._attr_is_opening = False
        self._attr_is_closing = False
        self._attr_current_cover_position = None
        self._attr_current_cover_tilt_position = None

    async def async_added_to_hass(self) -> None:
        """Follow the state of the member covers."""
        # Member entity IDs may not be assigned yet, so filter at event time.
        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_STATE_CHANGED,
                self._async_member_changed,
                event_filter=self._is_member_event,
            )
        )
        self._update_from_members()

    @callback
    def _is_member_event(self, event_data: EventStateChangedData) -> bool:
        return any(m.entity_id == event_data["entity_id"] for m in self._members)

    @callback
    def _async_member_changed(self, event: Event[EventStateChangedData]) -> None:
        self._update_from_members()
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        """Return True if at least one member is available."""
        return any(member.available for member in self._members)

    def _update_from_members(self) -> None:
        positions = [
            m.current_cover_position
            for m in self._members
            if m.current_cover_position is not None
        ]
        tilts = [
            m.current_cover_tilt_position
            for m in self._members
            if m.current_cover_tilt_position is not None
        ]
        closed = [m.is_closed for m in self._members]
        self._attr_is_opening = any(m.is_opening for m in self._members)
        self._attr_is_closing = any(m.is_closing for m in self._members)
        self._attr_is_closed = None if any(c is None for c in closed) else all(closed)
        self._attr_current_cover_position = (
            round(sum(positions) / len(positions)) if positions else None
        )
        self._attr_current_cover_tilt_position = (
            round(sum(tilts) / len(tilts)) if tilts else None
        )

    def _send(self, payload: int) -> None:
        """Send one command to all member channels."""
        for member in self._members:
            member.apply_command_state(payload)
        try:
            self._transmitter.send(self.channels, payload)
        except EleroError as err:
            for member in self._members:
                member.mark_unreachable()
            raise HomeAssistantError(str(err)) from err
        finally:
            for member in self._members:
                if member.hass is not None and member.entity_id is not None:
                    member.schedule_update_ha_state()

    def open_cover(self, **kwargs: Any) -> None:
        """Open all covers of the group."""
        self._send(PAYLOAD_UP)

    def close_cover(self, **kwargs: Any) -> None:
        """Close all covers of the group."""
        self._send(PAYLOAD_DOWN)

    def stop_cover(self, **kwargs: Any) -> None:
        """Stop all covers of the group."""
        self._send(PAYLOAD_STOP)

    def set_cover_position(self, **kwargs: Any) -> None:
        """Move all covers to the closest Elero position."""
        self._send(position_to_payload(kwargs[ATTR_POSITION]))

    def open_cover_tilt(self, **kwargs: Any) -> None:
        """Move all covers into the intermediate position."""
        self._send(PAYLOAD_INTERMEDIATE_POS)

    def close_cover_tilt(self, **kwargs: Any) -> None:
        """Move all covers into the ventilation/tilting position."""
        self._send(PAYLOAD_VENTILATION_POS_TILTING)

    def stop_cover_tilt(self, **kwargs: Any) -> None:
        """Stop all covers of the group."""
        self._send(PAYLOAD_STOP)

    def set_cover_tilt_position(self, **kwargs: Any) -> None:
        """Move all covers to the closest Elero tilt position."""
        self._send(tilt_to_payload(kwargs[ATTR_TILT_POSITION]))
