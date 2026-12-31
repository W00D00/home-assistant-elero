"""Support for Elero lights (switching and dimming receivers).

Based on the light platform of matrixx567 (Martin), light branch of
https://github.com/matrixx567/home-assistant-elero, rewritten for config
entries. The light platform is kept apart from the covers: it has its own
entities and devices, and shares the transmitter and its polling
(EleroCoordinator) with the covers.

Commands (as on the remote):
- turn on: UP, then "button released" (a short press)
- turn off: STOP
- effects of dimmable lights: dim up (UP), dim down (DOWN) and the two
  brightness levels stored in the receiver (ventilation and intermediate
  command). The levels are programmed with the remote; the effect values
  min_brightness and max_brightness are only historical names (issue #98)

A dimmer changes its brightness only while UP or DOWN is held (a short press
only switches it on), so dim up and dim down hold the button for the
configured hold time before "button released" (issue #87, hf31).
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from homeassistant.components.light import (
    ATTR_EFFECT,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    ATTR_CHANNELS,
    ATTR_ELERO_STATE,
    CONF_CHANNEL,
    CONF_DIM_HOLD_TIME,
    CONF_DIMMABLE,
    CONF_SUBENTRY_ID,
    DEFAULT_DIM_HOLD_TIME,
    DOMAIN,
    entry_lights,
    light_model,
    light_unique_id,
    receiver_device_info,
)
from .coordinator import EleroCoordinator
from .transmitter import (
    INFO_BOTTOM_POSITION_STOP,
    INFO_INTERMEDIATE_POSITION_STOP,
    INFO_STOPPED_IN_UNDEFINED_POSITION,
    INFO_SWITCHING_DEVICE_SWITCHED_OFF,
    INFO_SWITCHING_DEVICE_SWITCHED_ON,
    INFO_TILT_VENTILATION_POS_STOP,
    INFO_TOP_POSITION_STOP,
    PAYLOAD_DOWN,
    PAYLOAD_INTERMEDIATE_POS,
    PAYLOAD_STOP,
    PAYLOAD_UP,
    PAYLOAD_VENTILATION_POS_TILTING,
    EleroError,
)

if TYPE_CHECKING:
    from . import EleroConfigEntry

_LOGGER = logging.getLogger(__name__)

# The transmitter hands the serial line over by priority (see cover.py).
PARALLEL_UPDATES = 0

EFFECT_DIM_UP = "dim_up"
EFFECT_DIM_DOWN = "dim_down"
EFFECT_MIN_BRIGHTNESS = "min_brightness"
EFFECT_MAX_BRIGHTNESS = "max_brightness"

# Effects that hold UP or DOWN for the hold time of the light.
DIM_EFFECTS = frozenset({EFFECT_DIM_UP, EFFECT_DIM_DOWN})

# Effect -> command. UP and DOWN are followed by "button released".
EFFECT_PAYLOADS: dict[str, int] = {
    EFFECT_DIM_UP: PAYLOAD_UP,
    EFFECT_DIM_DOWN: PAYLOAD_DOWN,
    EFFECT_MIN_BRIGHTNESS: PAYLOAD_VENTILATION_POS_TILTING,
    EFFECT_MAX_BRIGHTNESS: PAYLOAD_INTERMEDIATE_POS,
}
PRESSED_PAYLOADS = frozenset({PAYLOAD_UP, PAYLOAD_DOWN})

# Elero state -> light on/off. Other states leave the light state unchanged.
ON_STATES = frozenset(
    {
        INFO_SWITCHING_DEVICE_SWITCHED_ON,
        # The two stored brightness levels of a dimmer.
        INFO_INTERMEDIATE_POSITION_STOP,
        INFO_TILT_VENTILATION_POS_STOP,
        # Dimmers that report cover states (issue #98): full and dimmed.
        INFO_BOTTOM_POSITION_STOP,
        INFO_STOPPED_IN_UNDEFINED_POSITION,
    }
)
OFF_STATES = frozenset(
    {
        INFO_SWITCHING_DEVICE_SWITCHED_OFF,
        # Dimmers that report cover states (issue #98).
        INFO_TOP_POSITION_STOP,
    }
)
# Cover states of a dimmer. The answer to a command may still carry the state
# from before it, so they set on/off only when no command is under way.
COVER_STATES = frozenset(
    {
        INFO_TOP_POSITION_STOP,
        INFO_BOTTOM_POSITION_STOP,
        INFO_STOPPED_IN_UNDEFINED_POSITION,
    }
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EleroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Elero lights of a transmitter."""
    coordinator = entry.runtime_data.coordinator
    for options in entry_lights(entry):
        light = EleroLight(
            coordinator,
            name=options[CONF_NAME],
            channel=options[CONF_CHANNEL],
            dimmable=options.get(CONF_DIMMABLE, False),
            dim_hold_time=options.get(CONF_DIM_HOLD_TIME, DEFAULT_DIM_HOLD_TIME),
        )
        # Each light belongs to its subentry (see the cover platform).
        async_add_entities([light], config_subentry_id=options[CONF_SUBENTRY_ID])


class EleroLight(CoordinatorEntity[EleroCoordinator], LightEntity):
    """An Elero switching or dimming receiver on one transmitter channel."""

    _attr_has_entity_name = True
    _attr_translation_key = "elero_light"
    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes = {ColorMode.ONOFF}  # noqa: RUF012

    def __init__(
        self,
        coordinator: EleroCoordinator,
        name: str,
        channel: int,
        dimmable: bool,
        dim_hold_time: float = DEFAULT_DIM_HOLD_TIME,
    ) -> None:
        """Initialize the light."""
        super().__init__(coordinator)
        transmitter = coordinator.transmitter
        self._transmitter = transmitter
        self.channel = channel
        self._dim_hold_time = dim_hold_time
        self._attr_unique_id = light_unique_id(transmitter.serial_number, channel)
        self._attr_name = None
        self._attr_device_info = DeviceInfo(
            **receiver_device_info(self._attr_unique_id, name, light_model(dimmable))
        )
        if dimmable:
            self._attr_supported_features = LightEntityFeature.EFFECT
            self._attr_effect_list = list(EFFECT_PAYLOADS)
        self._attr_is_on = None
        self._attr_extra_state_attributes = {ATTR_CHANNELS: [channel]}
        # Commands under way (see COVER_STATES).
        self._commands_pending = 0
        # The response last taken over (ChannelState.serial).
        self._seen_serial = 0
        self._take_over_response()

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
        """Set the state from the last response, if it is a new one."""
        state = self.coordinator.data.get(self.channel)
        if state is None or state.serial == self._seen_serial:
            return
        self._seen_serial = state.serial
        status = state.status
        self._attr_extra_state_attributes = {
            ATTR_CHANNELS: [self.channel],
            ATTR_ELERO_STATE: status,
        }
        if self._commands_pending and status in COVER_STATES:
            return
        if status in ON_STATES:
            self._attr_is_on = True
        elif status in OFF_STATES:
            self._attr_is_on = False
        else:
            _LOGGER.debug(
                "Elero light '%s' ch %s: state '%s' is not a light state",
                self.entity_id,
                self.channel,
                status,
            )

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch the light on, or run a dimming effect."""
        payload = PAYLOAD_UP
        hold = 0.0
        effect = kwargs.get(ATTR_EFFECT)
        if effect is not None and self.effect_list:
            payload = EFFECT_PAYLOADS.get(effect, PAYLOAD_UP)
            if effect in DIM_EFFECTS:
                hold = self._dim_hold_time
        await self._async_send(payload, is_on=True, hold=hold)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch the light off."""
        await self._async_send(PAYLOAD_STOP, is_on=False)

    async def _async_send(self, payload: int, is_on: bool, hold: float = 0.0) -> None:
        """Set the optimistic state, send the command, write the state.

        The answer of the receiver arrives before the command returns and
        replaces the optimistic state, except for the COVER_STATES: these
        count from the next status query on. While a button is held, the status
        queries wait (like before a timed STOP of a cover), so no other
        telegram goes between the press and the release.
        """
        self._attr_is_on = is_on
        self._commands_pending += 1
        token = None
        if hold:
            token = self.coordinator.async_set_stop_deadline(
                self.channel, self.hass.loop.time() + hold
            )
        try:
            await self.hass.async_add_executor_job(self._send, payload, hold)
        except EleroError as err:
            self.coordinator.async_process_responses()
            self.coordinator.async_set_unreachable(self.channel, err)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="communication_error",
                translation_placeholders={
                    "transmitter": self._transmitter.serial_number,
                    "error": str(err),
                },
            ) from err
        else:
            self.coordinator.async_process_responses()
        finally:
            self._commands_pending -= 1
            if hold:
                self.coordinator.async_set_stop_deadline(self.channel, None, token)
            self.async_write_ha_state()

    def _send(self, payload: int, hold: float = 0.0) -> None:
        """Send a command; UP and DOWN as a button press held for hold seconds.

        Without hold it is a short press. Runs in the executor, so waiting
        here does not block Home Assistant.
        """
        self._transmitter.send([self.channel], payload)
        if payload in PRESSED_PAYLOADS:
            if hold:
                time.sleep(hold)
            self._transmitter.button_released(self.channel)
