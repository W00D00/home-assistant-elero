"""Support for Elero lights (switching and dimming receivers).

Based on the light platform of matrixx567 (Martin), light branch of
https://github.com/matrixx567/home-assistant-elero, rewritten for config
entries. The light platform is kept apart from the covers: it has its own
entities, devices and polling timer and only shares the transmitter.

Commands (as on the remote):
- turn on: UP, then "button released" (a short press)
- turn off: STOP
- effects of dimmable lights: dim up (UP), dim down (DOWN), minimum
  brightness (ventilation command), maximum brightness (intermediate command)
"""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.components.light import (
    ATTR_EFFECT,
    DOMAIN as LIGHT_DOMAIN,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import slugify

from .const import (
    ATTR_CHANNELS,
    ATTR_ELERO_STATE,
    CONF_CHANNEL,
    CONF_DIMMABLE,
    CONF_SUBENTRY_ID,
    DOMAIN,
    SCAN_INTERVAL_SECONDS,
    entry_lights,
    light_model,
    light_unique_id,
    receiver_device_info,
)
from .transmitter import (
    INFO_INTERMEDIATE_POSITION_STOP,
    INFO_SWITCHING_DEVICE_SWITCHED_OFF,
    INFO_SWITCHING_DEVICE_SWITCHED_ON,
    INFO_TILT_VENTILATION_POS_STOP,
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

# The transmitter hands the serial line over by priority (see cover.py).
PARALLEL_UPDATES = 0

EFFECT_DIM_UP = "dim_up"
EFFECT_DIM_DOWN = "dim_down"
EFFECT_MIN_BRIGHTNESS = "min_brightness"
EFFECT_MAX_BRIGHTNESS = "max_brightness"

# Effect -> command. UP and DOWN are followed by "button released".
EFFECT_PAYLOADS: dict[str, int] = {
    EFFECT_DIM_UP: PAYLOAD_UP,
    EFFECT_DIM_DOWN: PAYLOAD_DOWN,
    EFFECT_MIN_BRIGHTNESS: PAYLOAD_VENTILATION_POS_TILTING,
    EFFECT_MAX_BRIGHTNESS: PAYLOAD_INTERMEDIATE_POS,
}
PRESSED_PAYLOADS = frozenset({PAYLOAD_UP, PAYLOAD_DOWN})

# Elero state -> light on/off. Other states leave the light state unknown.
ON_STATES = frozenset(
    {
        INFO_SWITCHING_DEVICE_SWITCHED_ON,
        # Maximum and minimum brightness of a dimmer.
        INFO_INTERMEDIATE_POSITION_STOP,
        INFO_TILT_VENTILATION_POS_STOP,
    }
)
OFF_STATES = frozenset({INFO_SWITCHING_DEVICE_SWITCHED_OFF})


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EleroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Elero lights of a transmitter."""
    transmitter = entry.runtime_data.transmitter
    lights: list[EleroLight] = []
    for options in entry_lights(entry):
        light = EleroLight(
            transmitter,
            name=options[CONF_NAME],
            channel=options[CONF_CHANNEL],
            dimmable=options.get(CONF_DIMMABLE, False),
        )
        # Each light belongs to its subentry (see the cover platform).
        async_add_entities([light], config_subentry_id=options[CONF_SUBENTRY_ID])
        lights.append(light)
    if not lights:
        return
    _async_start_polling(hass, entry, lights)


@callback
def _async_start_polling(
    hass: HomeAssistant, entry: EleroConfigEntry, lights: list[EleroLight]
) -> None:
    """Poll the lights of the transmitter one after another, in one cycle."""
    interval = timedelta(seconds=SCAN_INTERVAL_SECONDS)
    running = False

    async def _async_poll(_now: datetime) -> None:
        nonlocal running
        if running:
            return
        running = True
        try:
            for light in lights:
                if light.hass is not None and light.entity_id is not None:
                    await light.async_update_ha_state(force_refresh=True)
        finally:
            running = False

    entry.async_on_unload(
        async_track_time_interval(
            hass,
            _async_poll,
            interval,
            name=f"Elero transmitter {entry.title} light polling",
            cancel_on_shutdown=True,
        )
    )


class EleroLight(LightEntity):
    """An Elero switching or dimming receiver on one transmitter channel."""

    _attr_has_entity_name = True
    # Polled by the light cycle of the transmitter (see _async_start_polling).
    _attr_should_poll = False
    _attr_translation_key = "elero_light"
    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes = {ColorMode.ONOFF}  # noqa: RUF012

    def __init__(
        self,
        transmitter: EleroTransmitter,
        name: str,
        channel: int,
        dimmable: bool,
    ) -> None:
        """Initialize the light."""
        self._transmitter = transmitter
        self.channel = channel
        self._attr_unique_id = light_unique_id(transmitter.serial_number, channel)
        self._attr_name = None
        self.entity_id = f"{LIGHT_DOMAIN}.{slugify(name)}"
        self._attr_device_info = DeviceInfo(
            **receiver_device_info(self._attr_unique_id, name, light_model(dimmable))
        )
        if dimmable:
            self._attr_supported_features = LightEntityFeature.EFFECT
            self._attr_effect_list = list(EFFECT_PAYLOADS)
        self._attr_is_on = None
        self._elero_state: str | None = None
        self._reachable = True
        self._attr_extra_state_attributes = {ATTR_CHANNELS: [channel]}
        transmitter.register_channel(channel, self.response_handler)

    async def async_added_to_hass(self) -> None:
        """Poll the initial state in the background."""
        self.async_schedule_update_ha_state(force_refresh=True)

    async def async_will_remove_from_hass(self) -> None:
        """Unregister the channel callback."""
        self._transmitter.unregister_channel(self.channel)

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
        if self.channel not in self._transmitter.learned_channels:
            # Not taught to the stick (see the repair issue): a query would
            # only block the serial line until it times out.
            return
        try:
            self._transmitter.info(self.channel)
        except EleroError as err:
            self._set_unreachable(err)
        else:
            self._set_reachable()

    def _set_unreachable(self, err: Exception) -> None:
        """Mark the receiver as not answering; logged once."""
        if self._reachable:
            _LOGGER.info(
                "Elero light on channel %s of transmitter '%s' is unavailable: %s",
                self.channel,
                self._transmitter.serial_number,
                err,
            )
        self._reachable = False

    def _set_reachable(self) -> None:
        """Mark the receiver as answering; logged once when it is back."""
        if not self._reachable:
            _LOGGER.info(
                "Elero light on channel %s of transmitter '%s' is available again",
                self.channel,
                self._transmitter.serial_number,
            )
        self._reachable = True

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch the light on, or run a dimming effect."""
        payload = PAYLOAD_UP
        effect = kwargs.get(ATTR_EFFECT)
        if effect is not None and self.effect_list:
            payload = EFFECT_PAYLOADS.get(effect, PAYLOAD_UP)
        await self._async_send(payload, is_on=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch the light off."""
        await self._async_send(PAYLOAD_STOP, is_on=False)

    async def _async_send(self, payload: int, is_on: bool) -> None:
        """Set the optimistic state, send the command, write the state."""
        self._attr_is_on = is_on
        try:
            await self.hass.async_add_executor_job(self._send, payload)
        finally:
            self.async_write_ha_state()

    def _send(self, payload: int) -> None:
        """Send a command; UP and DOWN as a short button press."""
        try:
            self._transmitter.send([self.channel], payload)
            if payload in PRESSED_PAYLOADS:
                self._transmitter.button_released(self.channel)
        except EleroError as err:
            self._set_unreachable(err)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="communication_error",
                translation_placeholders={
                    "transmitter": self._transmitter.serial_number,
                    "error": str(err),
                },
            ) from err
        self._set_reachable()

    def response_handler(self, response: dict[str, Any]) -> None:
        """Handle a response of the receiver (called from the executor)."""
        status = response["status"]
        self._elero_state = status
        self._attr_extra_state_attributes = {
            ATTR_CHANNELS: [self.channel],
            ATTR_ELERO_STATE: status,
        }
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
        if self.hass is not None and self.entity_id is not None:
            self.schedule_update_ha_state()
