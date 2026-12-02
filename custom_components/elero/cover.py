"""Support for Elero cover components."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any

import voluptuous as vol

from homeassistant.components.cover import (
    ATTR_POSITION,
    ATTR_TILT_POSITION,
    DOMAIN as COVER_DOMAIN,
    PLATFORM_SCHEMA as COVER_PLATFORM_SCHEMA,
    CoverEntity,
    CoverEntityFeature,
)
from homeassistant.const import (
    CONF_COVERS,
    CONF_DEVICE_CLASS,
    CONF_NAME,
    EVENT_STATE_CHANGED,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import dispatcher_send
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.util import slugify

from .const import (
    ATTR_CHANNELS,
    ATTR_ELERO_STATE,
    CONF_CHANNEL,
    CONF_CHANNELS,
    CONF_GROUP_ID,
    CONF_INTERMEDIATE_POSITION,
    CONF_SUBENTRY_ID,
    CONF_SUPPORTED_FEATURES,
    CONF_TILT_STEP,
    CONF_TRANSMITTER_SERIAL_NUMBER,
    CONF_VENTILATION_POSITION,
    DEFAULT_ELERO_DEVICE_CLASS,
    DEFAULT_INTERMEDIATE_POSITION,
    DEFAULT_TILT_STEP,
    DEFAULT_VENTILATION_POSITION,
    DIRECTION_UP,
    DOMAIN,
    ELERO_COVER_DEVICE_CLASSES,
    MAX_CHANNEL,
    MIN_CHANNEL,
    SCAN_INTERVAL_SECONDS,
    SUPPORTED_FEATURES,
    cover_unique_id,
    entry_covers,
    entry_groups,
    group_unique_id,
    receiver_device_info,
    signal_elero_state,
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

# All covers share one serial line, which the transmitter hands over by
# priority (commands before status queries). Home Assistant's own queue would
# put a command behind every waiting status query, so it is turned off.
PARALLEL_UPDATES = 0

# While a receiver moves, it is polled this often instead of every scan
# interval, so the end position shows up within seconds.
FAST_POLL_INTERVAL = timedelta(seconds=2)
# A full run takes well under a minute. A receiver that still reports moving
# after this many fast polls is left to the normal polling.
FAST_POLL_MAX = 60

# Position slider values. The ventilation and intermediate positions are
# the defaults; each cover can set its own (see _with_positions).
POSITION_CLOSED = 0
POSITION_TILT_VENTILATION = DEFAULT_VENTILATION_POSITION
POSITION_UNDEFINED = 50
POSITION_INTERMEDIATE = DEFAULT_INTERMEDIATE_POSITION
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
MOVING_STATES = frozenset(
    {INFO_START_TO_MOVE_UP, INFO_MOVING_UP, INFO_START_TO_MOVE_DOWN, INFO_MOVING_DOWN}
)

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


def features_from_names(names: list[str]) -> CoverEntityFeature:
    """Return the HA feature flags for a list of Elero feature names."""
    features = CoverEntityFeature(0)
    for name in names:
        features |= SUPPORTED_FEATURES[name]
    return features


def position_to_payload(
    position: int,
    ventilation: int = DEFAULT_VENTILATION_POSITION,
    intermediate: int = DEFAULT_INTERMEDIATE_POSITION,
) -> int:
    """Map a slider position to the Elero command of the closest position.

    0 = down, 100 = up, plus the ventilation/tilt and intermediate positions
    of the cover (default 25 and 75). Halfway between two positions, the
    lower one wins.
    """
    targets = sorted(
        [
            (POSITION_CLOSED, PAYLOAD_DOWN),
            (ventilation, PAYLOAD_VENTILATION_POS_TILTING),
            (intermediate, PAYLOAD_INTERMEDIATE_POS),
            (POSITION_OPEN, PAYLOAD_UP),
        ],
        key=lambda target: target[0],
    )
    return min(targets, key=lambda target: abs(target[0] - position))[1]


def _with_positions(
    state: tuple[bool | None, bool, bool, int | None, int | None],
    ventilation: int,
    intermediate: int,
) -> tuple[bool | None, bool, bool, int | None, int | None]:
    """Replace the default ventilation/intermediate position of a state.

    Applies to the cover position and the tilt position.
    """

    def _replace(value: int | None) -> int | None:
        if value == POSITION_TILT_VENTILATION:
            return ventilation
        if value == POSITION_INTERMEDIATE:
            return intermediate
        return value

    closed, opening, closing, position, tilt = state
    return closed, opening, closing, _replace(position), _replace(tilt)


def tilt_to_payload(
    tilt_position: int,
    ventilation: int = DEFAULT_VENTILATION_POSITION,
    intermediate: int = DEFAULT_INTERMEDIATE_POSITION,
) -> int:
    """Map a tilt slider position to the closer of the two programmed positions.

    Halfway between them, the lower one wins (with the defaults 25 and 75:
    0-50 ventilation, 51-100 intermediate).
    """
    targets = sorted(
        [
            (ventilation, PAYLOAD_VENTILATION_POS_TILTING),
            (intermediate, PAYLOAD_INTERMEDIATE_POS),
        ],
        key=lambda target: target[0],
    )
    return min(targets, key=lambda target: abs(target[0] - tilt_position))[1]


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

    for options in entry_covers(entry):
        cover = EleroCover(
            transmitter,
            name=options[CONF_NAME],
            channel=options[CONF_CHANNEL],
            elero_device_class=options.get(
                CONF_DEVICE_CLASS, DEFAULT_ELERO_DEVICE_CLASS
            ),
            supported_features=options[CONF_SUPPORTED_FEATURES],
            ventilation_position=options.get(
                CONF_VENTILATION_POSITION, DEFAULT_VENTILATION_POSITION
            ),
            intermediate_position=options.get(
                CONF_INTERMEDIATE_POSITION, DEFAULT_INTERMEDIATE_POSITION
            ),
            tilt_step=options.get(CONF_TILT_STEP, DEFAULT_TILT_STEP),
        )
        runtime.covers[cover.channel] = cover
        # Each cover belongs to its subentry, so its device links to the
        # cover settings.
        async_add_entities([cover], config_subentry_id=options[CONF_SUBENTRY_ID])

    for options in entry_groups(entry):
        members = [
            runtime.covers[channel]
            for channel in options[CONF_CHANNELS]
            if channel in runtime.covers
        ]
        if not members:
            _LOGGER.warning(
                "Elero group '%s' has no configured covers", options[CONF_NAME]
            )
            continue
        async_add_entities(
            [
                EleroGroupCover(
                    transmitter,
                    name=options[CONF_NAME],
                    group_id=options[CONF_GROUP_ID],
                    members=members,
                    supported_features=options[CONF_SUPPORTED_FEATURES],
                )
            ],
            config_subentry_id=options[CONF_SUBENTRY_ID],
        )
    _async_start_polling(hass, entry, list(runtime.covers.values()))


@callback
def _async_start_polling(
    hass: HomeAssistant, entry: EleroConfigEntry, covers: list[EleroCover]
) -> None:
    """Poll all covers of the transmitter one after another in one cycle.

    One timer per transmitter instead of one per cover, so the polls do not
    pile up on the one serial line and the radio traffic stays low.
    """
    interval = timedelta(seconds=SCAN_INTERVAL_SECONDS)
    running = False

    async def _async_poll(_now: datetime) -> None:
        nonlocal running
        if running:
            return
        running = True
        try:
            for cover in covers:
                if cover.hass is not None and cover.entity_id is not None:
                    await cover.async_update_ha_state(force_refresh=True)
        finally:
            running = False

    entry.async_on_unload(
        async_track_time_interval(
            hass,
            _async_poll,
            interval,
            name=f"Elero transmitter {entry.title} polling",
            cancel_on_shutdown=True,
        )
    )


def entity_id_for(name: str) -> str:
    """Return the entity ID suggested for a new cover.

    Without it, Home Assistant prefixes new entity IDs with the transmitter
    name. Existing entities keep their entity ID.
    """
    return f"{COVER_DOMAIN}.{slugify(name)}"


def cover_device_info(
    transmitter: EleroTransmitter, unique_id: str, name: str, model: str
) -> DeviceInfo:
    """Return the device of a cover or group (see receiver_device_info)."""
    return DeviceInfo(**receiver_device_info(unique_id, name, model))


class _EleroCommands(CoverEntity):
    """Cover services mapped to Elero commands.

    The command is sent in the executor and the state is written right
    after it. The receivers are polled 2 seconds after a command, and every
    2 seconds while they move (see EleroCover.request_fast_poll).
    """

    _ventilation_position = DEFAULT_VENTILATION_POSITION
    _intermediate_position = DEFAULT_INTERMEDIATE_POSITION
    _tilt_step = DEFAULT_TILT_STEP

    def _send(self, payload: int) -> None:
        raise NotImplementedError

    async def _async_send(self, payload: int) -> None:
        try:
            await self.hass.async_add_executor_job(self._send, payload)
        finally:
            self.async_write_ha_state()

    async def async_open_cover(self, **kwargs: Any) -> None:
        """Open the cover."""
        await self._async_send(PAYLOAD_UP)

    async def async_close_cover(self, **kwargs: Any) -> None:
        """Close the cover."""
        await self._async_send(PAYLOAD_DOWN)

    async def async_stop_cover(self, **kwargs: Any) -> None:
        """Stop the cover."""
        await self._async_send(PAYLOAD_STOP)

    async def async_set_cover_position(self, **kwargs: Any) -> None:
        """Move the cover to the closest Elero position."""
        await self._async_send(
            position_to_payload(
                kwargs[ATTR_POSITION],
                self._ventilation_position,
                self._intermediate_position,
            )
        )

    async def async_open_cover_tilt(self, **kwargs: Any) -> None:
        """Move into the intermediate position."""
        await self._async_send(PAYLOAD_INTERMEDIATE_POS)

    async def async_close_cover_tilt(self, **kwargs: Any) -> None:
        """Move into the ventilation/tilting position."""
        await self._async_send(PAYLOAD_VENTILATION_POS_TILTING)

    async def async_stop_cover_tilt(self, **kwargs: Any) -> None:
        """Stop the cover."""
        await self._async_send(PAYLOAD_STOP)

    async def async_set_cover_tilt_position(self, **kwargs: Any) -> None:
        """Move the cover tilt to the closest Elero tilt position."""
        await self._async_send(
            tilt_to_payload(
                kwargs[ATTR_TILT_POSITION],
                self._ventilation_position,
                self._intermediate_position,
            )
        )

    async def async_tilt_step(
        self, direction: str, duration: int | None = None
    ) -> None:
        """Move a little: UP or DOWN, then STOP after duration milliseconds.

        Turns the slats of a venetian blind by a small step, like a short
        press on the remote. The STOP goes out duration milliseconds after the
        stick confirmed UP or DOWN, and before any waiting status query.
        """
        if duration is None:
            duration = self._tilt_step
        await self._async_send(
            PAYLOAD_UP if direction == DIRECTION_UP else PAYLOAD_DOWN
        )
        await asyncio.sleep(duration / 1000)
        await self._async_send(PAYLOAD_STOP)


class EleroCover(_EleroCommands):
    """Representation of an Elero cover on one transmitter channel."""

    _attr_has_entity_name = True
    # Polled by the shared cycle of the transmitter (see _async_start_polling).
    _attr_should_poll = False

    def __init__(
        self,
        transmitter: EleroTransmitter,
        name: str,
        channel: int,
        elero_device_class: str,
        supported_features: list[str],
        ventilation_position: int = DEFAULT_VENTILATION_POSITION,
        intermediate_position: int = DEFAULT_INTERMEDIATE_POSITION,
        tilt_step: int = DEFAULT_TILT_STEP,
    ) -> None:
        """Initialize the cover."""
        self._transmitter = transmitter
        self.channel = channel
        self._ventilation_position = ventilation_position
        self._intermediate_position = intermediate_position
        self._tilt_step = tilt_step
        self._state_map = {
            status: _with_positions(state, ventilation_position, intermediate_position)
            for status, state in STATE_MAP.items()
        }
        self._command_state = {
            payload: _with_positions(state, ventilation_position, intermediate_position)
            for payload, state in COMMAND_STATE.items()
        }
        serial_number = transmitter.serial_number
        # Keep the legacy unique ID so existing entities are taken over.
        self._attr_unique_id = cover_unique_id(serial_number, channel)
        # The cover is the main entity of its device and has its name.
        self._attr_name = None
        self.entity_id = entity_id_for(name)
        self._attr_device_class = ELERO_COVER_DEVICE_CLASSES[elero_device_class]
        self._attr_supported_features = features_from_names(supported_features)
        self._attr_device_info = cover_device_info(
            transmitter, self._attr_unique_id, name, elero_device_class.capitalize()
        )
        transmitter.register_channel(channel, self.response_handler)
        self._reachable = True
        self._attr_extra_state_attributes = {ATTR_CHANNELS: [channel]}
        self._elero_state: str | None = None
        self._fast_poll_cancel: CALLBACK_TYPE | None = None
        self._fast_polls_left = FAST_POLL_MAX
        self._removed = False
        # CoverEntity has no defaults for these; the state is written before
        # the first response of the receiver arrives.
        self._set_unknown()

    async def async_added_to_hass(self) -> None:
        """Poll the initial state in the background.

        Not done with update_before_add, as polling all channels of a slow
        stick would delay the platform setup.
        """
        self.async_schedule_update_ha_state(force_refresh=True)

    async def async_will_remove_from_hass(self) -> None:
        """Unregister the channel callback and stop fast polling."""
        self._removed = True
        if self._fast_poll_cancel is not None:
            self._fast_poll_cancel()
            self._fast_poll_cancel = None
        self._transmitter.unregister_channel(self.channel)

    def request_fast_poll(self, moving: bool, restart: bool = False) -> None:
        """Poll again soon while the receiver moves.

        Called from the executor thread. A command restarts fast polling; a
        response keeps it going while the receiver reports moving.
        """
        if self.hass is not None:
            self.hass.loop.call_soon_threadsafe(
                self._async_request_fast_poll, moving, restart
            )

    @callback
    def _async_request_fast_poll(self, moving: bool, restart: bool) -> None:
        if restart or not moving:
            self._fast_polls_left = FAST_POLL_MAX
        if (
            not moving
            or self._removed
            or self._fast_poll_cancel is not None
            or self._fast_polls_left <= 0
        ):
            return
        self._fast_poll_cancel = async_call_later(
            self.hass, FAST_POLL_INTERVAL, self._async_fast_poll
        )

    @callback
    def _async_fast_poll(self, _now: datetime) -> None:
        self._fast_poll_cancel = None
        self._fast_polls_left -= 1
        if not self._removed:
            self.async_schedule_update_ha_state(force_refresh=True)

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
            if self.channel not in self._transmitter.learned_channels:
                # Not taught to the stick (see the repair issue): a query
                # would only block the serial line until it times out.
                self._notify_state()
                return
            self._transmitter.info(self.channel)
        except EleroError as err:
            self.mark_unreachable(err)
        else:
            self._set_reachable()
        self._notify_state()

    def _notify_state(self) -> None:
        """Pass the raw state and availability on to the state sensor.

        Called from the executor thread.
        """
        if self.hass is not None:
            dispatcher_send(
                self.hass,
                signal_elero_state(self._transmitter.serial_number, self.channel),
                self._elero_state,
                self.available,
            )

    def _send(self, payload: int) -> None:
        """Apply the optimistic state and send a command.

        The optimistic state is set first, so the real response of the
        receiver (dispatched during send) wins.
        """
        self.apply_command_state(payload)
        try:
            self._transmitter.send([self.channel], payload)
        except EleroError as err:
            self.mark_unreachable(err)
            self.schedule_update_ha_state()
            self._notify_state()
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="communication_error",
                translation_placeholders={
                    "transmitter": self._transmitter.serial_number,
                    "error": str(err),
                },
            ) from err
        # The answer to a command may still show the old state, so the
        # receiver is polled shortly after every command with a fresh fast
        # poll budget, and as long as it reports moving.
        self.request_fast_poll(moving=True, restart=True)

    def mark_unreachable(self, err: Exception) -> None:
        """Mark the receiver as not answering until the next successful poll.

        Logged once when it becomes unavailable, not on every failed poll.
        """
        if self._reachable:
            _LOGGER.info(
                "Elero receiver on channel %s of transmitter '%s' is unavailable: %s",
                self.channel,
                self._transmitter.serial_number,
                err,
            )
        self._reachable = False

    def _set_reachable(self) -> None:
        """Mark the receiver as answering; logged once when it is back."""
        if not self._reachable:
            _LOGGER.info(
                "Elero receiver on channel %s of transmitter '%s' is available again",
                self.channel,
                self._transmitter.serial_number,
            )
        self._reachable = True

    def apply_command_state(self, payload: int) -> None:
        """Set the optimistic state after a command."""
        self._set_state(self._command_state[payload])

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
        if status in self._state_map:
            self._set_state(self._state_map[status])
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
        self._notify_state()
        self.request_fast_poll(moving=status in MOVING_STATES)


class EleroGroupCover(_EleroCommands):
    """Several Elero channels controlled with one radio telegram.

    Uses the channel bit mask of the "Easy Send" command, so all members move
    at the same time instead of one after another. The state is derived from
    the member covers.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        transmitter: EleroTransmitter,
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
        self._attr_unique_id = group_unique_id(serial_number, group_id)
        self._attr_supported_features = features_from_names(supported_features)
        device_classes = {member.device_class for member in members}
        self._attr_device_class = (
            device_classes.pop() if len(device_classes) == 1 else None
        )
        self._attr_name = None
        self.entity_id = entity_id_for(name)
        self._attr_device_info = cover_device_info(
            transmitter, self._attr_unique_id, name, "Elero group"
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
                member.mark_unreachable(err)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="communication_error",
                translation_placeholders={
                    "transmitter": self._transmitter.serial_number,
                    "error": str(err),
                },
            ) from err
        else:
            # Real sticks do not confirm group telegrams, so the members
            # poll until they report their end position.
            for member in self._members:
                member.request_fast_poll(moving=True, restart=True)
        finally:
            for member in self._members:
                if member.hass is not None and member.entity_id is not None:
                    member.schedule_update_ha_state()
