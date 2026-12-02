"""Elero buttons: move a cover into its programmed positions.

Every receiver can store a ventilation (tilting) and an intermediate
position, programmed with the remote. The cover entity reaches them through
the tilt services (close tilt = ventilation, open tilt = intermediate), which
dashboards and voice assistants rarely offer. These buttons send the same
commands with one press.

The buttons are created for every cover but disabled by default, because a
receiver without programmed positions does not react to them. They are
enabled per cover in the entity settings.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import CONF_DEVICE_CLASS, CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    CONF_CHANNEL,
    CONF_SUBENTRY_ID,
    DEFAULT_ELERO_DEVICE_CLASS,
    DOMAIN,
    button_unique_id,
    cover_unique_id,
    entry_covers,
    signal_elero_state,
)
from .cover import EleroCover, cover_device_info

if TYPE_CHECKING:
    from . import EleroConfigEntry, EleroRuntimeData

# The commands go through the cover, which hands them to the transmitter.
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class EleroButtonDescription(ButtonEntityDescription):
    """A programmed position and the cover service that moves into it."""

    press_fn: Callable[[EleroCover], Coroutine[Any, Any, None]]


BUTTONS: tuple[EleroButtonDescription, ...] = (
    EleroButtonDescription(
        key="ventilation",
        translation_key="ventilation",
        entity_registry_enabled_default=False,
        press_fn=lambda cover: cover.async_close_cover_tilt(),
    ),
    EleroButtonDescription(
        key="intermediate",
        translation_key="intermediate",
        entity_registry_enabled_default=False,
        press_fn=lambda cover: cover.async_open_cover_tilt(),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EleroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the ventilation and intermediate buttons of every cover."""
    runtime = entry.runtime_data
    for options in entry_covers(entry):
        # The buttons belong to the subentry and device of their cover.
        async_add_entities(
            [
                EleroPositionButton(
                    runtime,
                    description,
                    options[CONF_NAME],
                    options[CONF_CHANNEL],
                    options.get(CONF_DEVICE_CLASS, DEFAULT_ELERO_DEVICE_CLASS),
                )
                for description in BUTTONS
            ],
            config_subentry_id=options[CONF_SUBENTRY_ID],
        )


class EleroPositionButton(ButtonEntity):
    """Move a cover into its programmed ventilation or intermediate position."""

    entity_description: EleroButtonDescription
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        runtime: EleroRuntimeData,
        description: EleroButtonDescription,
        cover_name: str,
        channel: int,
        elero_device_class: str,
    ) -> None:
        """Initialize the button."""
        self.entity_description = description
        self._runtime = runtime
        self.channel = channel
        self._serial_number = runtime.transmitter.serial_number
        self._attr_unique_id = button_unique_id(
            self._serial_number, channel, description.key
        )
        # Same device as the cover, so the name reads "<cover> Ventilation".
        self._attr_device_info = cover_device_info(
            runtime.transmitter,
            cover_unique_id(self._serial_number, channel),
            cover_name,
            elero_device_class.capitalize(),
        )
        self._attr_available = False

    async def async_added_to_hass(self) -> None:
        """Follow the availability of the cover on the same channel."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_elero_state(self._serial_number, self.channel),
                self._async_update_state,
            )
        )
        # The cover may have answered before this button was added.
        if (cover := self._runtime.covers.get(self.channel)) is not None:
            self._async_update_state(cover.elero_state, cover.available)

    @callback
    def _async_update_state(self, _elero_state: str | None, available: bool) -> None:
        """Take over the availability of the receiver."""
        self._attr_available = available
        self.async_write_ha_state()

    async def async_press(self) -> None:
        """Send the command of the programmed position."""
        cover = self._runtime.covers.get(self.channel)
        if cover is None or cover.hass is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="cover_not_set_up",
                translation_placeholders={"channel": str(self.channel)},
            )
        await self.entity_description.press_fn(cover)
