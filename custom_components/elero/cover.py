"""Support for Elero cover components."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
import time
from typing import TYPE_CHECKING, Any

import voluptuous as vol

from homeassistant.components.cover import (
    ATTR_CURRENT_POSITION,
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
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    ATTR_CHANNELS,
    ATTR_ELERO_STATE,
    CONF_CHANNEL,
    CONF_CHANNELS,
    CONF_GROUP_ID,
    CONF_INTERMEDIATE_POSITION,
    CONF_INVERT_DIRECTION,
    CONF_SUBENTRY_ID,
    CONF_SUPPORTED_FEATURES,
    CONF_TILT_STEP,
    CONF_TRANSMITTER_SERIAL_NUMBER,
    CONF_TRAVEL_LEARNING,
    CONF_TRAVEL_MIDPOINT,
    CONF_TRAVEL_MIDPOINT_UP,
    CONF_TRAVEL_SAMPLES_DOWN,
    CONF_TRAVEL_SAMPLES_UP,
    CONF_TRAVEL_TIME_DOWN,
    CONF_TRAVEL_TIME_UP,
    CONF_VENTILATION_POSITION,
    DEFAULT_ELERO_DEVICE_CLASS,
    DEFAULT_INTERMEDIATE_POSITION,
    DEFAULT_INVERT_DIRECTION,
    DEFAULT_TILT_STEP,
    DEFAULT_TRAVEL_LEARNING,
    DEFAULT_TRAVEL_MIDPOINT,
    DEFAULT_TRAVEL_MIDPOINT_UP,
    DEFAULT_TRAVEL_TIME,
    DEFAULT_VENTILATION_POSITION,
    DIRECTION_UP,
    DOMAIN,
    ELERO_COVER_DEVICE_CLASSES,
    MAX_CHANNEL,
    MIN_CHANNEL,
    SUPPORTED_FEATURES,
    cover_unique_id,
    entry_covers,
    entry_groups,
    group_unique_id,
    receiver_device_info,
)
from .coordinator import EleroCoordinator
from .learning import TravelLearner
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
from .travel import (
    DIRECTION_DOWN as TRAVEL_DOWN,
    DIRECTION_UP as TRAVEL_UP,
    TravelCalculator,
)

if TYPE_CHECKING:
    from . import EleroConfigEntry

_LOGGER = logging.getLogger(__name__)

# All covers share one serial line, which the transmitter hands over by
# priority (commands before status queries). Home Assistant's own queue would
# put a command behind every waiting status query, so it is turned off.
PARALLEL_UPDATES = 0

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

# Time based position estimate (covers with travel times).
# Receiver states that end a movement in a known position.
KNOWN_POSITION_STATES = frozenset(
    {
        INFO_TOP_POSITION_STOP,
        INFO_BOTTOM_POSITION_STOP,
        INFO_INTERMEDIATE_POSITION_STOP,
        INFO_TILT_VENTILATION_POS_STOP,
        INFO_TOP_POS_STOP_WICH_TILT_POS,
        INFO_BOTTOM_POS_STOP_WICH_INT_POS,
    }
)
TRAVEL_DIRECTIONS = {
    INFO_START_TO_MOVE_UP: TRAVEL_UP,
    INFO_MOVING_UP: TRAVEL_UP,
    INFO_START_TO_MOVE_DOWN: TRAVEL_DOWN,
    INFO_MOVING_DOWN: TRAVEL_DOWN,
}
# Seconds after a command of Home Assistant in which a moving receiver is
# taken as moved by it. Later movements come from a remote: their start is
# unknown, so the position is unknown until the next end position.
TRAVEL_COMMAND_WINDOW = 120.0
# How often the estimated position is written while the cover moves.
TRAVEL_UPDATE_INTERVAL = timedelta(seconds=1)
# A target closer than this (%) to the estimate needs no movement.
TRAVEL_TOLERANCE = 1.0
# The estimate starts and stops when a command was written to the stick, not
# when its answer arrived (the receiver answers after it acted, typically
# 0.5-1 s later). Older write times (seconds) are taken as this old.
TRAVEL_MAX_SEND_AGE = 6.0
# A receiver may still report moving shortly after a STOP (its state lags).
# Such a report within this many seconds after the STOP was written does not
# restart the estimate.
TRAVEL_STOP_SETTLE = 3.0
# While a full run is measured (see learning.py), the receiver is polled
# this often (seconds) from this share of the expected travel time on, so
# the arrival in the end position is known well. It stops this many
# seconds after the expected arrival.
END_POLL_INTERVAL = 0.5
# A learned travel time is saved if it differs this much (seconds).
LEARNED_MIN_CHANGE = 0.2
END_POLL_FROM = 0.9
END_POLL_EXTRA = 5.0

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
    inverted: bool = False,
) -> int:
    """Map a slider position to the Elero command of the closest position.

    0 = down, 100 = up (inverted: 0 = up, 100 = down), plus the
    ventilation/tilt and intermediate positions of the cover (default 25 and
    75). Halfway between two positions, the lower one wins.
    """
    targets = sorted(
        [
            (POSITION_CLOSED, PAYLOAD_UP if inverted else PAYLOAD_DOWN),
            (ventilation, PAYLOAD_VENTILATION_POS_TILTING),
            (intermediate, PAYLOAD_INTERMEDIATE_POS),
            (POSITION_OPEN, PAYLOAD_DOWN if inverted else PAYLOAD_UP),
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


def invert_state(
    state: tuple[bool | None, bool, bool, int | None, int | None],
) -> tuple[bool | None, bool, bool, int | None, int | None]:
    """Return a state of a cover whose top end position is closed (awnings).

    The end positions swap (top = closed, 0 %; bottom = open, 100 %), and so
    do opening and closing. The programmed positions keep their value: it is
    set per cover on the inverted scale.
    """
    closed, opening, closing, position, tilt = state

    def _flip(value: int | None) -> int | None:
        if value == POSITION_OPEN:
            return POSITION_CLOSED
        if value == POSITION_CLOSED:
            return POSITION_OPEN
        return value

    position = _flip(position)
    if closed is not None:
        closed = position == POSITION_CLOSED and not opening and not closing
    return closed, closing, opening, position, _flip(tilt)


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
    coordinator = runtime.coordinator

    for options in entry_covers(entry):
        cover = EleroCover(
            coordinator,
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
            travel_time_up=options.get(CONF_TRAVEL_TIME_UP, DEFAULT_TRAVEL_TIME),
            travel_time_down=options.get(CONF_TRAVEL_TIME_DOWN, DEFAULT_TRAVEL_TIME),
            travel_midpoint=options.get(CONF_TRAVEL_MIDPOINT, DEFAULT_TRAVEL_MIDPOINT),
            travel_midpoint_up=options.get(
                CONF_TRAVEL_MIDPOINT_UP, DEFAULT_TRAVEL_MIDPOINT_UP
            ),
            travel_learning=options.get(CONF_TRAVEL_LEARNING, DEFAULT_TRAVEL_LEARNING),
            invert_direction=options.get(
                CONF_INVERT_DIRECTION, DEFAULT_INVERT_DIRECTION
            ),
            travel_samples_up=options.get(CONF_TRAVEL_SAMPLES_UP),
            travel_samples_down=options.get(CONF_TRAVEL_SAMPLES_DOWN),
            subentry_id=options[CONF_SUBENTRY_ID],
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
                    coordinator,
                    name=options[CONF_NAME],
                    group_id=options[CONF_GROUP_ID],
                    members=members,
                    supported_features=options[CONF_SUPPORTED_FEATURES],
                )
            ],
            config_subentry_id=options[CONF_SUBENTRY_ID],
        )


def cover_device_info(
    transmitter: EleroTransmitter, unique_id: str, name: str, model: str
) -> DeviceInfo:
    """Return the device of a cover or group (see receiver_device_info)."""
    return DeviceInfo(**receiver_device_info(unique_id, name, model))


class _EleroCommands(CoverEntity):
    """Cover services mapped to Elero commands.

    The optimistic state is written before the command is sent; the answer
    of the receiver replaces it. The receivers are polled 2 seconds after a
    command, and every 2 seconds while they move (see EleroCoordinator).
    """

    _ventilation_position = DEFAULT_VENTILATION_POSITION
    _intermediate_position = DEFAULT_INTERMEDIATE_POSITION
    _tilt_step = DEFAULT_TILT_STEP
    # Top end position = closed: open sends DOWN, close sends UP.
    _inverted = False
    _transmitter: EleroTransmitter
    _elero_coordinator: EleroCoordinator

    @property
    def _command_channels(self) -> list[int]:
        raise NotImplementedError

    def apply_command_state(self, payload: int) -> None:
        raise NotImplementedError

    def command_sent(self, payload: int, sent_age: float = 0.0) -> None:
        raise NotImplementedError

    def command_finished(self) -> None:
        raise NotImplementedError

    @callback
    def _async_write_states(self) -> None:
        raise NotImplementedError

    async def _async_send(self, payload: int) -> None:
        """Send a command to the channels of the entity.

        Answers of the receivers arrive on the event loop before the command
        returns, so they replace the optimistic state.
        """
        coordinator = self._elero_coordinator
        channels = self._command_channels
        self.apply_command_state(payload)
        try:
            written_at = await self.hass.async_add_executor_job(
                self._transmitter.send, channels, payload
            )
        except EleroError as err:
            coordinator.async_process_responses()
            for channel in channels:
                coordinator.async_set_unreachable(channel, err)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="communication_error",
                translation_placeholders={
                    "transmitter": self._transmitter.serial_number,
                    "error": str(err),
                },
            ) from err
        else:
            coordinator.async_process_responses()
            # How long ago the receivers got the telegram (both clocks are
            # monotonic seconds, the time of the timers is the loop clock).
            sent_age = (
                0.0
                if written_at is None
                else min(TRAVEL_MAX_SEND_AGE, max(0.0, time.monotonic() - written_at))
            )
            self.command_sent(payload, sent_age)
            # The answer to a command may still show the old state, and real
            # sticks do not confirm group telegrams, so the receivers are
            # polled shortly after every command with a fresh fast poll
            # budget, and as long as they report moving.
            for channel in channels:
                coordinator.async_request_fast_poll(channel, moving=True, restart=True)
        finally:
            self.command_finished()
            self._async_write_states()

    @property
    def _open_payload(self) -> int:
        return PAYLOAD_DOWN if self._inverted else PAYLOAD_UP

    @property
    def _close_payload(self) -> int:
        return PAYLOAD_UP if self._inverted else PAYLOAD_DOWN

    async def async_open_cover(self, **kwargs: Any) -> None:
        """Open the cover (UP; inverted: DOWN)."""
        await self._async_send(self._open_payload)

    async def async_close_cover(self, **kwargs: Any) -> None:
        """Close the cover (DOWN; inverted: UP)."""
        await self._async_send(self._close_payload)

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
                self._inverted,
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


class EleroCover(CoordinatorEntity[EleroCoordinator], _EleroCommands, RestoreEntity):
    """Representation of an Elero cover on one transmitter channel.

    With travel times, the position is estimated from the time the cover
    moves (see TravelCalculator), and a position is set by moving and
    stopping in time.
    """

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: EleroCoordinator,
        name: str,
        channel: int,
        elero_device_class: str,
        supported_features: list[str],
        ventilation_position: int = DEFAULT_VENTILATION_POSITION,
        intermediate_position: int = DEFAULT_INTERMEDIATE_POSITION,
        tilt_step: int = DEFAULT_TILT_STEP,
        travel_time_up: float = DEFAULT_TRAVEL_TIME,
        travel_time_down: float = DEFAULT_TRAVEL_TIME,
        travel_midpoint: float = DEFAULT_TRAVEL_MIDPOINT,
        travel_midpoint_up: float = DEFAULT_TRAVEL_MIDPOINT_UP,
        travel_learning: bool = DEFAULT_TRAVEL_LEARNING,
        travel_samples_up: list[float] | None = None,
        travel_samples_down: list[float] | None = None,
        subentry_id: str | None = None,
        invert_direction: bool = False,
    ) -> None:
        """Initialize the cover.

        With invert_direction, the top end position is closed (awnings). The
        travel estimate and the learned travel times stay in the directions of
        the motor (UP/DOWN); positions are mapped at the Home Assistant side.
        """
        super().__init__(coordinator)
        # One travel time is enough: the other direction takes the same.
        self._travel: TravelCalculator | None = None
        self._travel_midpoint = travel_midpoint
        # 0: the same as on the way down.
        self._travel_midpoint_up = travel_midpoint_up or None
        if travel_time_up > 0 or travel_time_down > 0:
            self._travel = TravelCalculator(
                travel_time_up or travel_time_down,
                travel_time_down or travel_time_up,
                travel_midpoint,
                self._travel_midpoint_up,
            )
        self._last_command_time: float | None = None
        self._last_command_payload: int | None = None
        # Loop time and target of the timed STOP ahead (debug log).
        self._timed_stop_due: float | None = None
        self._timed_stop_target: float | None = None
        # Token of the STOP deadline noted at the coordinator.
        self._stop_token: object = None
        # While a command is sent, its answer must not move the estimate:
        # command_sent does that with the write time of the command.
        self._command_pending = False
        self._cancel_travel_stop: CALLBACK_TYPE | None = None
        self._cancel_end_poll: CALLBACK_TYPE | None = None
        self.travel_learner = TravelLearner(travel_samples_up, travel_samples_down)
        self._travel_learning = travel_learning
        self._subentry_id = subentry_id
        self._cancel_travel_updates: CALLBACK_TYPE | None = None
        transmitter = coordinator.transmitter
        self._elero_coordinator = coordinator
        self._transmitter = transmitter
        self.channel = channel
        self._ventilation_position = ventilation_position
        self._intermediate_position = intermediate_position
        self._tilt_step = tilt_step
        self._inverted = invert_direction
        convert = invert_state if invert_direction else lambda state: state
        self._state_map = {
            status: _with_positions(
                convert(state), ventilation_position, intermediate_position
            )
            for status, state in STATE_MAP.items()
        }
        self._command_state = {
            payload: _with_positions(
                convert(state), ventilation_position, intermediate_position
            )
            for payload, state in COMMAND_STATE.items()
        }
        serial_number = transmitter.serial_number
        # Keep the legacy unique ID so existing entities are taken over.
        self._attr_unique_id = cover_unique_id(serial_number, channel)
        # The cover is the main entity of its device and has its name.
        self._attr_name = None
        self._attr_device_class = ELERO_COVER_DEVICE_CLASSES[elero_device_class]
        self._attr_supported_features = features_from_names(supported_features)
        if self._travel is not None:
            self._attr_supported_features |= CoverEntityFeature.SET_POSITION
        self._attr_device_info = cover_device_info(
            transmitter, self._attr_unique_id, name, elero_device_class.capitalize()
        )
        self._attr_extra_state_attributes = {ATTR_CHANNELS: [channel]}
        # The response last taken over (ChannelState.serial).
        self._seen_serial = 0
        # CoverEntity has no defaults for these; the state is written before
        # the first response of the receiver arrives.
        self._set_unknown()
        self._take_over_response()

    @property
    def _command_channels(self) -> list[int]:
        return [self.channel]

    @callback
    def _async_write_states(self) -> None:
        self.async_write_ha_state()

    @property
    def inverted(self) -> bool:
        """Return True if the top end position is closed."""
        return self._inverted

    @property
    def elero_state(self) -> str | None:
        """Return the last raw Elero state."""
        return self.coordinator.status(self.channel)

    @property
    def available(self) -> bool:
        """Return True if the channel is taught and the receiver answers."""
        return self.coordinator.channel_available(self.channel)

    async def async_update(self) -> None:
        """Poll only this receiver (homeassistant.update_entity)."""
        await self.coordinator.async_poll_channel(self.channel)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Take over a new response of the receiver."""
        self._take_over_response()
        self.async_write_ha_state()

    def _take_over_response(self) -> None:
        """Set the state from the last response, if it is a new one.

        Updates of other channels leave the (optimistic) state alone.
        """
        state = self.coordinator.data.get(self.channel)
        if state is None or state.serial == self._seen_serial:
            return
        self._seen_serial = state.serial
        status = state.status
        self._learn_response(status)
        self._attr_extra_state_attributes = {
            ATTR_CHANNELS: [self.channel],
            ATTR_ELERO_STATE: status,
        }
        if status in self._state_map:
            self._set_state(self._state_map[status])
            self._travel_take_over(status)
            return
        self._set_unknown()
        self._travel_take_over(status)
        if status in ERROR_STATES:
            _LOGGER.error(
                "Transmitter '%s' ch %s: error response '%s'",
                self._transmitter.serial_number,
                self.channel,
                status,
            )

    def apply_command_state(self, payload: int) -> None:
        """Set the optimistic state after a command."""
        self._set_state(self._command_state[payload])
        # The answer to the command may report moving before command_sent.
        self._last_command_time = self._now()
        self._command_pending = True
        self._apply_travel()

    def command_finished(self) -> None:
        """End the command (sent or failed)."""
        self._command_pending = False

    # Time based position estimate.

    def _now(self) -> float:
        """Return the monotonic time (seconds), the clock of the timers."""
        if self.hass is None:
            return time.monotonic()
        return self.hass.loop.time()

    def command_sent(self, payload: int, sent_age: float = 0.0) -> None:
        """Follow a command the stick has sent (time based estimate).

        sent_age: seconds since the telegram was written to the stick. The
        motor starts or stops then, not when the answer arrives, so the
        estimate (and the timed stop that follows it) uses the write time.
        """
        self._learn_command(payload)
        travel = self._travel
        if travel is None:
            return
        self._cancel_timed_stop()
        now = self._now() - sent_age
        self._last_command_time = now
        self._last_command_payload = payload
        if payload == PAYLOAD_STOP and self._timed_stop_due is not None:
            position = travel.position(now)
            _LOGGER.debug(
                "%s: timed stop written %.2f s after it was due (answer %.2f s "
                "later), estimate %s, target %s",
                self.entity_id,
                now - self._timed_stop_due,
                sent_age,
                None if position is None else round(position, 1),
                self._timed_stop_target,
            )
        self._timed_stop_due = None
        if payload in (PAYLOAD_UP, PAYLOAD_DOWN):
            travel.start(TRAVEL_UP if payload == PAYLOAD_UP else TRAVEL_DOWN, now)
        else:
            # STOP, or a programmed position the receiver reports when there.
            travel.stop(now)
            if payload == PAYLOAD_STOP:
                # Its answer may still report moving; the next poll tells.
                self._attr_is_opening = False
                self._attr_is_closing = False
        self._apply_travel()

    def _travel_take_over(self, status: str | None) -> None:
        """Update the estimate from an answer of the receiver."""
        travel = self._travel
        if travel is None:
            return
        now = self._now()
        direction = TRAVEL_DIRECTIONS.get(status) if status else None
        if status in KNOWN_POSITION_STATES:
            self._cancel_timed_stop()
            travel.set_position(self._to_motor(self._state_map[status][3]))
        elif self._command_pending and status not in ERROR_STATES:
            # The answer to a command that is being sent (moving or stopped):
            # command_sent starts or stops the estimate at the write time.
            pass
        elif direction is not None:
            if travel.direction != direction and not self._travel_at_end(direction):
                if self._stale_moving():
                    # Still moving in the answer of a poll right after STOP.
                    pass
                elif (
                    self._last_command_time is not None
                    and now - self._last_command_time < TRAVEL_COMMAND_WINDOW
                ):
                    travel.start(direction, now)
                else:
                    # Moved by a remote: where it started is unknown.
                    travel.set_position(None)
        elif travel.is_traveling:
            # Stopped (by a remote or the STOP command), or an error.
            travel.stop(now)
        self._apply_travel()

    def _stale_moving(self) -> bool:
        """Return True right after a STOP: a moving report is a late one."""
        return (
            self._last_command_payload == PAYLOAD_STOP
            and self._last_command_time is not None
            and self._now() - self._last_command_time < TRAVEL_STOP_SETTLE
        )

    def _to_motor(self, position: float | None) -> float | None:
        """Map a Home Assistant position to the travel estimate (100 = top).

        The same mapping turns an estimate into a Home Assistant position.
        """
        if position is None or not self._inverted:
            return position
        return POSITION_OPEN - position

    def _apply_travel(self) -> None:
        """Show the estimated position and keep it updated while moving."""
        travel = self._travel
        if travel is None:
            return
        now = self._now()
        position = travel.position(now)
        if travel.is_traveling and self._travel_at_end(travel.direction):
            # The estimate is at the end; the receiver reports it soon.
            travel.stop(now)
        if travel.is_traveling:
            opening = TRAVEL_DOWN if self._inverted else TRAVEL_UP
            self._attr_is_opening = travel.direction == opening
            self._attr_is_closing = travel.direction != opening
            if self._cancel_travel_updates is None and self.hass is not None:
                self._cancel_travel_updates = async_track_time_interval(
                    self.hass, self._async_travel_update, TRAVEL_UPDATE_INTERVAL
                )
        elif self._cancel_travel_updates is not None:
            self._cancel_travel_updates()
            self._cancel_travel_updates = None
        position = self._to_motor(position)
        if position is None:
            self._attr_current_cover_position = None
            return
        self._attr_current_cover_position = round(position)
        self._attr_is_closed = self._attr_current_cover_position == 0

    def _travel_at_end(self, direction: int) -> bool:
        """Return True if the estimate is at the end of a direction."""
        assert self._travel is not None
        position = self._travel.position(self._now())
        if position is None:
            return False
        if direction == TRAVEL_UP:
            return position >= 100
        return position <= 0

    @callback
    def _async_travel_update(self, _now: datetime) -> None:
        self._apply_travel()
        self.async_write_ha_state()

    # Learning the travel times from full runs (see learning.py).

    def _learn_command(self, payload: int) -> None:
        learner = self.travel_learner
        direction = {PAYLOAD_UP: TRAVEL_UP, PAYLOAD_DOWN: TRAVEL_DOWN}.get(payload)
        learner.command(direction, self._now())
        self._schedule_end_poll()

    def _learn_response(self, status: str | None) -> None:
        learner = self.travel_learner
        direction = learner.measuring
        measured = learner.response(status, self._now())
        if measured is None or direction is None:
            return
        _LOGGER.debug(
            "Transmitter '%s' ch %s: full run measured in %.1f s, learned %s",
            self._transmitter.serial_number,
            self.channel,
            measured,
            learner.as_dict(),
        )
        if self._travel_learning:
            self._save_learned(direction)

    def _save_learned(self, direction: int) -> None:
        """Save the measurements and the learned travel time of a direction.

        The cover settings show the learned time, and the cover takes it over
        at once; the entry is not reloaded for it (see _async_update_listener),
        which would also drop the runs other covers are measuring. A cover
        without travel times gets position control with its first one.
        """
        if self.hass is None or self._subentry_id is None:
            return
        entry = self.coordinator.config_entry
        subentry = entry.subentries.get(self._subentry_id)
        if subentry is None:
            return
        if direction == TRAVEL_UP:
            time_key, samples_key = CONF_TRAVEL_TIME_UP, CONF_TRAVEL_SAMPLES_UP
        else:
            time_key, samples_key = CONF_TRAVEL_TIME_DOWN, CONF_TRAVEL_SAMPLES_DOWN
        learner = self.travel_learner
        data = {
            **subentry.data,
            samples_key: [round(sample, 2) for sample in learner.samples[direction]],
        }
        learned = learner.learned(direction)
        current = subentry.data.get(time_key, DEFAULT_TRAVEL_TIME)
        if learned is not None and abs(learned - current) >= LEARNED_MIN_CHANGE:
            data[time_key] = learned
            _LOGGER.info(
                "Learned travel time %s of %s: %s s (was %s s)",
                "up" if direction == TRAVEL_UP else "down",
                self.entity_id,
                learned,
                current,
            )
            travel = self._travel
            if travel is None:
                # The other direction takes the same until it is learned.
                self._travel = TravelCalculator(
                    learned,
                    learned,
                    self._travel_midpoint,
                    self._travel_midpoint_up,
                )
                self._attr_supported_features |= CoverEntityFeature.SET_POSITION
            elif direction == TRAVEL_UP:
                travel.travel_time_up = learned
            else:
                travel.travel_time_down = learned
        self.hass.config_entries.async_update_subentry(entry, subentry, data=data)

    def _expected_travel_time(self, direction: int) -> float | None:
        """Return the travel time expected for a full run."""
        if learned := self.travel_learner.learned(direction):
            return learned
        travel = self._travel
        if travel is None:
            return None
        if direction == TRAVEL_UP:
            return travel.travel_time_up
        return travel.travel_time_down

    def _stop_end_poll(self) -> None:
        if self._cancel_end_poll is not None:
            self._cancel_end_poll()
            self._cancel_end_poll = None

    def _schedule_end_poll(self) -> None:
        """Poll often around the expected arrival of a measured run."""
        self._stop_end_poll()
        learner = self.travel_learner
        direction = learner.measuring
        if direction is None or self.hass is None:
            return
        expected = self._expected_travel_time(direction)
        elapsed = learner.elapsed(self._now())
        if not expected or elapsed is None or elapsed > expected + END_POLL_EXTRA:
            return
        delay = max(END_POLL_INTERVAL, expected * END_POLL_FROM - elapsed)
        self._cancel_end_poll = async_call_later(self.hass, delay, self._async_end_poll)

    @callback
    def _async_end_poll(self, _now: datetime) -> None:
        self._cancel_end_poll = None
        if self.travel_learner.measuring is None:
            return
        self.coordinator.config_entry.async_create_background_task(
            self.hass,
            self._async_end_poll_run(),
            name=f"{self.entity_id} end position poll",
        )

    async def _async_end_poll_run(self) -> None:
        await self.coordinator.async_poll_channel(self.channel)
        self._schedule_end_poll()

    def _cancel_timed_stop(self) -> None:
        if self._cancel_travel_stop is not None:
            self._cancel_travel_stop()
            self._cancel_travel_stop = None
            self.coordinator.async_set_stop_deadline(
                self.channel, None, self._stop_token
            )

    async def async_set_cover_position(self, **kwargs: Any) -> None:
        """Move the cover to a position.

        With travel times: move up or down and stop when the estimate
        reaches the position. Otherwise the closest Elero position.
        """
        travel = self._travel
        if travel is None:
            await super().async_set_cover_position(**kwargs)
            return
        target = float(kwargs[ATTR_POSITION])
        if target >= 100:
            await self._async_send(self._open_payload)
            return
        if target <= 0:
            await self._async_send(self._close_payload)
            return
        # From here on in the directions of the motor (100 = top).
        target = self._to_motor(target)
        assert target is not None
        current = travel.position(self._now())
        if current is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="position_unknown",
                translation_placeholders={"entity_id": self.entity_id},
            )
        if abs(target - current) < TRAVEL_TOLERANCE:
            if travel.is_traveling:
                await self._async_send(PAYLOAD_STOP)
            return
        direction = TRAVEL_UP if target > current else TRAVEL_DOWN
        if travel.direction != direction:
            await self._async_send(
                PAYLOAD_UP if direction == TRAVEL_UP else PAYLOAD_DOWN
            )
        else:
            self._cancel_timed_stop()
        current = travel.position(self._now())
        if current is None or not travel.is_traveling:
            return
        if (target - current) * travel.direction <= 0:
            # Already there or beyond while the command was sent (e.g. the
            # stick answered only a retry): stop now, not after the time to
            # come back from the other side.
            _LOGGER.debug(
                "%s: set position %s already passed (estimate %.1f), stop now",
                self.entity_id,
                target,
                current,
            )
            delay = 0.0
        else:
            delay = travel.travel_time(current, target)
        self._timed_stop_due = self._now() + delay
        self._timed_stop_target = target
        _LOGGER.debug(
            "%s: set position %s from %.1f (100 = top), %s for %.2f s",
            self.entity_id,
            target,
            current,
            "up" if travel.direction == TRAVEL_UP else "down",
            delay,
        )
        self._cancel_travel_stop = async_call_later(
            self.hass, delay, self._async_timed_stop
        )
        # No status query may block the serial line when the STOP is due.
        self._stop_token = self.coordinator.async_set_stop_deadline(
            self.channel, self._now() + delay
        )

    @callback
    def _async_timed_stop(self, _now: datetime) -> None:
        """Stop the cover in the position set."""
        self._cancel_travel_stop = None
        if self._timed_stop_due is not None:
            _LOGGER.debug(
                "%s: timed stop, timer %.2f s late",
                self.entity_id,
                self._now() - self._timed_stop_due,
            )
        self.hass.async_create_task(self._async_send_timed_stop(), eager_start=True)

    async def _async_send_timed_stop(self) -> None:
        # The status queries wait until the STOP is out, also when it is late.
        token = self._stop_token
        try:
            await self._async_send(PAYLOAD_STOP)
        except HomeAssistantError as err:
            _LOGGER.error("Could not stop %s in position: %s", self.entity_id, err)
        finally:
            self.coordinator.async_set_stop_deadline(self.channel, None, token)

    async def async_added_to_hass(self) -> None:
        """Restore the estimated position after a restart."""
        await super().async_added_to_hass()
        travel = self._travel
        if travel is None or travel.is_traveling:
            return
        if travel.position(self._now()) is None and (
            last_state := await self.async_get_last_state()
        ):
            position = last_state.attributes.get(ATTR_CURRENT_POSITION)
            if isinstance(position, (int, float)):
                travel.set_position(self._to_motor(float(position)))
                self._apply_travel()
                self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        """Cancel the timers of the position estimate."""
        self._cancel_timed_stop()
        self._stop_end_poll()
        if self._cancel_travel_updates is not None:
            self._cancel_travel_updates()
            self._cancel_travel_updates = None
        await super().async_will_remove_from_hass()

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
        coordinator: EleroCoordinator,
        name: str,
        group_id: str,
        members: list[EleroCover],
        supported_features: list[str],
    ) -> None:
        """Initialize the group."""
        transmitter = coordinator.transmitter
        self._elero_coordinator = coordinator
        self._transmitter = transmitter
        self._members = members
        self.channels = sorted(member.channel for member in members)
        # One telegram moves all members the same way, so open and close are
        # inverted only if all members are.
        inverted = {member.inverted for member in members}
        self._inverted = inverted == {True}
        if len(inverted) > 1:
            _LOGGER.warning(
                "Elero group '%s' mixes covers with and without inverted "
                "direction; open and close follow the covers without it",
                name,
            )
        serial_number = transmitter.serial_number
        self._attr_unique_id = group_unique_id(serial_number, group_id)
        self._attr_supported_features = features_from_names(supported_features)
        device_classes = {member.device_class for member in members}
        self._attr_device_class = (
            device_classes.pop() if len(device_classes) == 1 else None
        )
        self._attr_name = None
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

    @property
    def _command_channels(self) -> list[int]:
        return self.channels

    def apply_command_state(self, payload: int) -> None:
        """Set the optimistic state of all members."""
        for member in self._members:
            member.apply_command_state(payload)

    def command_sent(self, payload: int, sent_age: float = 0.0) -> None:
        """Let the members follow the command (time based estimate)."""
        for member in self._members:
            member.command_sent(payload, sent_age)

    def command_finished(self) -> None:
        """End the command of all members."""
        for member in self._members:
            member.command_finished()

    @callback
    def _async_write_states(self) -> None:
        """Write the member states; the group follows them."""
        for member in self._members:
            if member.hass is not None and member.entity_id is not None:
                member.async_write_ha_state()
