"""Config flow for the Elero integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentry,
    ConfigSubentryData,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_DEVICE_CLASS, CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)
from homeassistant.helpers.service_info.usb import UsbServiceInfo
from homeassistant.util.ulid import ulid_now

from .const import (
    CONF_BAUDRATE,
    CONF_BYTESIZE,
    CONF_CHANNEL,
    CONF_CHANNELS,
    CONF_CONNECTION,
    CONF_COVERS,
    CONF_DEVICE_PATH,
    CONF_DIM_HOLD_TIME,
    CONF_DIMMABLE,
    CONF_GROUP_ID,
    CONF_GROUPS,
    CONF_INTERMEDIATE_POSITION,
    CONF_INVERT_DIRECTION,
    CONF_LIGHTS,
    CONF_PARITY,
    CONF_REMOTE_TRANSMITTERS_ADDRESS,
    CONF_STOPBITS,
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
    CONF_YAML_IMPORTED,
    CONNECTION_REMOTE,
    CONNECTION_SERIAL,
    DEFAULT_BAUDRATE,
    DEFAULT_BYTESIZE,
    DEFAULT_DIM_HOLD_TIME,
    DEFAULT_ELERO_DEVICE_CLASS,
    DEFAULT_INTERMEDIATE_POSITION,
    DEFAULT_INVERT_DIRECTION,
    DEFAULT_PARITY,
    DEFAULT_STOPBITS,
    DEFAULT_SUPPORTED_FEATURES,
    DEFAULT_TILT_STEP,
    DEFAULT_TRAVEL_LEARNING,
    DEFAULT_TRAVEL_MIDPOINT,
    DEFAULT_TRAVEL_MIDPOINT_UP,
    DEFAULT_TRAVEL_TIME,
    DEFAULT_VENTILATION_POSITION,
    DOMAIN,
    ELERO_COVER_DEVICE_CLASSES,
    MAX_CHANNEL,
    MAX_DIM_HOLD_TIME,
    MAX_PROGRAMMED_POSITION,
    MAX_TILT_STEP,
    MAX_TRAVEL_TIME,
    MIN_CHANNEL,
    MIN_DIM_HOLD_TIME,
    MIN_PROGRAMMED_POSITION,
    MIN_TILT_STEP,
    MIN_TRAVEL_TIME,
    SUBENTRY_COVER,
    SUBENTRY_GROUP,
    SUBENTRY_LIGHT,
    SUPPORTED_FEATURES,
    channel_subentry_unique_id,
    entry_covers,
    entry_lights,
)
from .transmitter import EleroError, list_serial_ports

_LOGGER = logging.getLogger(__name__)

CONF_ADD_CHANNELS = "add_channels"


def transmitter_title(serial_number: str) -> str:
    """Return the config entry title of a transmitter."""
    return f"Elero Transmitter {serial_number}"


def cover_option(
    name: str,
    channel: int,
    device_class: str = DEFAULT_ELERO_DEVICE_CLASS,
    supported_features: list[str] | None = None,
) -> dict[str, Any]:
    """Build the stored options of a cover."""
    return {
        CONF_CHANNEL: channel,
        CONF_NAME: name,
        CONF_DEVICE_CLASS: device_class,
        CONF_SUPPORTED_FEATURES: list(supported_features or DEFAULT_SUPPORTED_FEATURES),
    }


# Cover settings stored only when set in the options flow; covers without
# them use the defaults.
COVER_POSITION_SETTINGS = {
    CONF_VENTILATION_POSITION: DEFAULT_VENTILATION_POSITION,
    CONF_INTERMEDIATE_POSITION: DEFAULT_INTERMEDIATE_POSITION,
    CONF_TILT_STEP: DEFAULT_TILT_STEP,
}


# Full travel times in seconds; 0 turns the time based position estimate off.
COVER_TRAVEL_SETTINGS = {
    CONF_TRAVEL_TIME_UP: DEFAULT_TRAVEL_TIME,
    CONF_TRAVEL_TIME_DOWN: DEFAULT_TRAVEL_TIME,
}
# Shown after the travel times in the cover form.
# 0 = the same as on the way down.
# Up first, like the travel times.
COVER_TRAVEL_SHAPE_SETTINGS = {
    CONF_TRAVEL_MIDPOINT_UP: DEFAULT_TRAVEL_MIDPOINT_UP,
    CONF_TRAVEL_MIDPOINT: DEFAULT_TRAVEL_MIDPOINT,
}


def cover_settings(user_input: dict[str, Any]) -> dict[str, int | float | bool]:
    """Return the position, tilt step and travel time settings of a cover form.

    Positions and the tilt step are int, travel times float seconds.
    """
    settings: dict[str, int | float | bool] = {
        key: int(user_input.get(key, default))
        for key, default in COVER_POSITION_SETTINGS.items()
    }
    settings.update(
        {
            key: round(float(user_input.get(key, default)), 1)
            for key, default in COVER_TRAVEL_SETTINGS.items()
        }
    )
    settings.update(
        {
            key: int(user_input.get(key, default))
            for key, default in COVER_TRAVEL_SHAPE_SETTINGS.items()
        }
    )
    settings[CONF_TRAVEL_LEARNING] = bool(
        user_input.get(CONF_TRAVEL_LEARNING, DEFAULT_TRAVEL_LEARNING)
    )
    settings[CONF_INVERT_DIRECTION] = bool(
        user_input.get(CONF_INVERT_DIRECTION, DEFAULT_INVERT_DIRECTION)
    )
    return settings


def group_option(
    name: str,
    channels: list[int],
    supported_features: list[str],
    group_id: str | None = None,
) -> dict[str, Any]:
    """Build the stored options of an Elero group."""
    return {
        CONF_GROUP_ID: group_id or ulid_now(),
        CONF_NAME: name,
        CONF_CHANNELS: sorted(channels),
        CONF_SUPPORTED_FEATURES: list(supported_features),
    }


def light_option(
    name: str,
    channel: int,
    dimmable: bool = False,
    dim_hold_time: float = DEFAULT_DIM_HOLD_TIME,
) -> dict[str, Any]:
    """Build the stored options of a light."""
    return {
        CONF_CHANNEL: channel,
        CONF_NAME: name,
        CONF_DIMMABLE: dimmable,
        CONF_DIM_HOLD_TIME: dim_hold_time,
    }


def entry_options(
    covers: list[dict[str, Any]],
    groups: list[dict[str, Any]] | None = None,
    lights: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the options of a config entry, covers and lights sorted by channel.

    The lights key is only stored if there are lights, so the options of
    transmitters without lights stay the same as before.
    """
    options: dict[str, Any] = {
        CONF_COVERS: sorted(covers, key=lambda cover: cover[CONF_CHANNEL]),
        CONF_GROUPS: list(groups or []),
    }
    if lights:
        options[CONF_LIGHTS] = sorted(lights, key=lambda light: light[CONF_CHANNEL])
    return options


def cover_subentry(cover: dict[str, Any]) -> ConfigSubentryData:
    """Return the subentry of a cover built with cover_option.

    The name is the subentry title.
    """
    data = {
        key: value
        for key, value in cover.items()
        if key not in (CONF_NAME, CONF_SUBENTRY_ID)
    }
    return ConfigSubentryData(
        data=data,
        subentry_type=SUBENTRY_COVER,
        title=cover[CONF_NAME],
        unique_id=channel_subentry_unique_id(cover[CONF_CHANNEL]),
    )


def group_subentry(group: dict[str, Any]) -> ConfigSubentryData:
    """Return the subentry of a group built with group_option.

    The group ID stays in the data: it is part of the unique ID of the
    group entity.
    """
    return ConfigSubentryData(
        data={
            CONF_GROUP_ID: group[CONF_GROUP_ID],
            CONF_CHANNELS: sorted(group[CONF_CHANNELS]),
            CONF_SUPPORTED_FEATURES: list(group[CONF_SUPPORTED_FEATURES]),
        },
        subentry_type=SUBENTRY_GROUP,
        title=group[CONF_NAME],
        unique_id=None,
    )


def light_subentry(light: dict[str, Any]) -> ConfigSubentryData:
    """Return the subentry of a light built with light_option."""
    data = {
        CONF_CHANNEL: light[CONF_CHANNEL],
        CONF_DIMMABLE: light.get(CONF_DIMMABLE, False),
    }
    # Lights migrated from before 4.20 have none: the light uses the default.
    if CONF_DIM_HOLD_TIME in light:
        data[CONF_DIM_HOLD_TIME] = light[CONF_DIM_HOLD_TIME]
    return ConfigSubentryData(
        data=data,
        subentry_type=SUBENTRY_LIGHT,
        title=light[CONF_NAME],
        unique_id=channel_subentry_unique_id(light[CONF_CHANNEL]),
    )


def _serial_defaults() -> dict[str, Any]:
    return {
        CONF_BAUDRATE: DEFAULT_BAUDRATE,
        CONF_BYTESIZE: DEFAULT_BYTESIZE,
        CONF_PARITY: DEFAULT_PARITY,
        CONF_STOPBITS: DEFAULT_STOPBITS,
    }


def _test_connection(data: dict[str, Any]) -> set[int]:
    """Connect to the transmitter and return its taught channels (blocking)."""
    # Deferred import: __init__ imports this module's package.
    from . import create_transmitter  # noqa: PLC0415

    transmitter = create_transmitter(data)
    try:
        transmitter.connect()
        return transmitter.learned_channels
    finally:
        transmitter.close_serial()


def _features_selector() -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=list(SUPPORTED_FEATURES),
            multiple=True,
            mode=SelectSelectorMode.LIST,
            translation_key=CONF_SUPPORTED_FEATURES,
        )
    )


def _device_class_selector() -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[k.replace(" ", "_") for k in ELERO_COVER_DEVICE_CLASSES],
            mode=SelectSelectorMode.DROPDOWN,
            translation_key=CONF_DEVICE_CLASS,
        )
    )


def _device_class_to_option(device_class: str) -> str:
    return device_class.replace(" ", "_")


def _option_to_device_class(option: str) -> str:
    return option.replace("_", " ")


class EleroConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for an Elero transmitter."""

    VERSION = 3
    MINOR_VERSION = 3

    def __init__(self) -> None:
        """Initialize the flow."""
        self._discovered: dict[str, Any] = {}

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return the flows to add and change covers, groups and lights."""
        return {
            SUBENTRY_COVER: CoverSubentryFlow,
            SUBENTRY_GROUP: GroupSubentryFlow,
            SUBENTRY_LIGHT: LightSubentryFlow,
        }

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose how the transmitter is connected."""
        return self.async_show_menu(
            step_id="user", menu_options=[CONNECTION_SERIAL, CONNECTION_REMOTE]
        )

    async def async_step_serial(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set up a locally connected transmitter stick."""
        errors: dict[str, str] = {}
        ports = await self.hass.async_add_executor_job(list_serial_ports)
        serial_by_path = {port.path: port.serial_number for port in ports}

        if user_input is not None:
            device_path = user_input[CONF_DEVICE_PATH]
            serial_number = (
                user_input.get(CONF_TRANSMITTER_SERIAL_NUMBER)
                or serial_by_path.get(device_path)
                or ""
            ).strip()
            if not serial_number:
                errors[CONF_TRANSMITTER_SERIAL_NUMBER] = "serial_number_required"
            else:
                data = {
                    CONF_CONNECTION: CONNECTION_SERIAL,
                    CONF_DEVICE_PATH: device_path,
                    CONF_TRANSMITTER_SERIAL_NUMBER: serial_number,
                    **_serial_defaults(),
                }
                return await self._async_validate_and_create(
                    data, user_input[CONF_ADD_CHANNELS], errors
                )

        options = [
            SelectOptionDict(
                value=port.path,
                label=f"{port.path} ({port.serial_number})"
                if port.serial_number
                else port.path,
            )
            for port in ports
        ]
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_DEVICE_PATH,
                    default=options[0]["value"] if options else vol.UNDEFINED,
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=options,
                        custom_value=True,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(CONF_TRANSMITTER_SERIAL_NUMBER): TextSelector(),
                vol.Required(CONF_ADD_CHANNELS, default=True): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="serial",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_remote(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set up a transmitter stick connected over the network (ser2net)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {
                CONF_CONNECTION: CONNECTION_REMOTE,
                CONF_REMOTE_TRANSMITTERS_ADDRESS: user_input[
                    CONF_REMOTE_TRANSMITTERS_ADDRESS
                ].strip(),
                CONF_TRANSMITTER_SERIAL_NUMBER: user_input[
                    CONF_TRANSMITTER_SERIAL_NUMBER
                ].strip(),
            }
            return await self._async_validate_and_create(
                data, user_input[CONF_ADD_CHANNELS], errors
            )

        schema = vol.Schema(
            {
                vol.Required(CONF_REMOTE_TRANSMITTERS_ADDRESS): TextSelector(),
                vol.Required(CONF_TRANSMITTER_SERIAL_NUMBER): TextSelector(),
                vol.Required(CONF_ADD_CHANNELS, default=True): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="remote",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_usb(self, discovery_info: UsbServiceInfo) -> ConfigFlowResult:
        """Handle a discovered Elero stick."""
        if not discovery_info.serial_number:
            return self.async_abort(reason="no_serial_number")
        await self.async_set_unique_id(discovery_info.serial_number)
        # The stored path is kept: it is the stable /dev/serial/by-id path and
        # setup finds a moved stick by its serial number anyway.
        self._abort_if_unique_id_configured()
        self._discovered = {
            CONF_CONNECTION: CONNECTION_SERIAL,
            CONF_DEVICE_PATH: discovery_info.device,
            CONF_TRANSMITTER_SERIAL_NUMBER: discovery_info.serial_number,
            **_serial_defaults(),
        }
        self.context["title_placeholders"] = {
            CONF_TRANSMITTER_SERIAL_NUMBER: discovery_info.serial_number
        }
        return await self.async_step_usb_confirm()

    async def async_step_usb_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm a discovered stick."""
        errors: dict[str, str] = {}
        if user_input is not None:
            return await self._async_validate_and_create(
                self._discovered, user_input[CONF_ADD_CHANNELS], errors
            )
        self._set_confirm_only()
        return self.async_show_form(
            step_id="usb_confirm",
            data_schema=vol.Schema(
                {vol.Required(CONF_ADD_CHANNELS, default=True): BooleanSelector()}
            ),
            description_placeholders={
                CONF_TRANSMITTER_SERIAL_NUMBER: self._discovered[
                    CONF_TRANSMITTER_SERIAL_NUMBER
                ],
                CONF_DEVICE_PATH: self._discovered[CONF_DEVICE_PATH],
            },
            errors=errors,
        )

    async def _async_validate_and_create(
        self, data: dict[str, Any], add_channels: bool, errors: dict[str, str]
    ) -> ConfigFlowResult:
        """Test the connection and create the entry."""
        serial_number = data[CONF_TRANSMITTER_SERIAL_NUMBER]
        await self.async_set_unique_id(serial_number, raise_on_progress=False)
        self._abort_if_unique_id_configured()

        try:
            channels = await self.hass.async_add_executor_job(_test_connection, data)
        except EleroError:
            errors["base"] = "cannot_connect"
            step_id = (
                "remote" if data[CONF_CONNECTION] == CONNECTION_REMOTE else "serial"
            )
            if self.source == "usb":
                step_id = "usb_confirm"
            return self.async_show_form(
                step_id=step_id,
                data_schema=self._schema_for_retry(step_id),
                errors=errors,
                description_placeholders={
                    CONF_TRANSMITTER_SERIAL_NUMBER: serial_number,
                    CONF_DEVICE_PATH: data.get(CONF_DEVICE_PATH, ""),
                },
            )

        covers = (
            [cover_option(f"Channel {ch}", ch) for ch in sorted(channels)]
            if add_channels
            else []
        )
        return self.async_create_entry(
            title=transmitter_title(serial_number),
            data=data,
            options={},
            subentries=[cover_subentry(cover) for cover in covers],
        )

    def _schema_for_retry(self, step_id: str) -> vol.Schema:
        if step_id == "remote":
            return vol.Schema(
                {
                    vol.Required(CONF_REMOTE_TRANSMITTERS_ADDRESS): TextSelector(),
                    vol.Required(CONF_TRANSMITTER_SERIAL_NUMBER): TextSelector(),
                    vol.Required(CONF_ADD_CHANNELS, default=True): BooleanSelector(),
                }
            )
        if step_id == "usb_confirm":
            return vol.Schema(
                {vol.Required(CONF_ADD_CHANNELS, default=True): BooleanSelector()}
            )
        return vol.Schema(
            {
                vol.Required(CONF_DEVICE_PATH): TextSelector(),
                vol.Optional(CONF_TRANSMITTER_SERIAL_NUMBER): TextSelector(),
                vol.Required(CONF_ADD_CHANNELS, default=True): BooleanSelector(),
            }
        )

    async def async_step_import(self, import_data: dict[str, Any]) -> ConfigFlowResult:
        """Import a transmitter and its covers from YAML.

        The YAML is imported once per transmitter. Existing entries are not
        overwritten; only covers whose channel is not configured yet are added,
        so changes made in the UI are kept and covers deleted in the UI do not
        come back while the YAML is still present.
        """
        data = {**import_data, CONF_YAML_IMPORTED: True}
        yaml_covers = data.pop(CONF_COVERS, [])
        serial_number = data[CONF_TRANSMITTER_SERIAL_NUMBER]
        custom_names = _legacy_custom_names(self.hass, serial_number)
        covers = _dedupe(
            [
                cover_option(
                    custom_names.get(cover[CONF_CHANNEL], cover[CONF_NAME]),
                    cover[CONF_CHANNEL],
                    cover[CONF_DEVICE_CLASS],
                    cover[CONF_SUPPORTED_FEATURES],
                )
                for cover in yaml_covers
            ]
        )

        await self.async_set_unique_id(serial_number, raise_on_progress=False)
        entry = self.hass.config_entries.async_entry_for_domain_unique_id(
            DOMAIN, serial_number
        )
        if entry is None:
            return self.async_create_entry(
                title=transmitter_title(serial_number),
                data=data,
                options={},
                subentries=[cover_subentry(cover) for cover in covers],
            )

        if entry.data.get(CONF_YAML_IMPORTED):
            return self.async_abort(reason="already_configured")

        configured = _used_channels(entry)
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_YAML_IMPORTED: True}
        )
        for cover in covers:
            if cover[CONF_CHANNEL] not in configured:
                self.hass.config_entries.async_add_subentry(
                    entry, ConfigSubentry(**cover_subentry(cover))
                )
        return self.async_abort(reason="already_configured")

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the connection of an existing transmitter."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        remote = entry.data.get(CONF_CONNECTION) == CONNECTION_REMOTE
        key = CONF_REMOTE_TRANSMITTERS_ADDRESS if remote else CONF_DEVICE_PATH

        ports = (
            [] if remote else await self.hass.async_add_executor_job(list_serial_ports)
        )

        if user_input is not None:
            data = {**entry.data, key: user_input[key].strip()}
            port_serial = next(
                (
                    port.serial_number
                    for port in ports
                    if data[key] in (port.path, port.device)
                ),
                None,
            )
            if port_serial and port_serial != entry.unique_id:
                errors["base"] = "wrong_stick"
            else:
                # The running entry holds the port (a ser2net server usually
                # accepts only one client), so release it for the test.
                unloaded = entry.state is ConfigEntryState.LOADED
                if unloaded:
                    await self.hass.config_entries.async_unload(entry.entry_id)
                try:
                    await self.hass.async_add_executor_job(_test_connection, data)
                except EleroError:
                    errors["base"] = "cannot_connect"
                    if unloaded:
                        await self.hass.config_entries.async_setup(entry.entry_id)
                else:
                    return self.async_update_reload_and_abort(entry, data=data)

        if remote:
            selector: Any = TextSelector()
        else:
            selector = SelectSelector(
                SelectSelectorConfig(
                    options=[port.path for port in ports],
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {vol.Required(key, default=entry.data.get(key, "")): selector}
            ),
            errors=errors,
        )


def _legacy_custom_names(hass: HomeAssistant, serial_number: str) -> dict[int, str]:
    """Return the names users gave legacy (YAML) cover entities, by channel.

    They become the cover names shown in the options.
    """
    registry = er.async_get(hass)
    names: dict[int, str] = {}
    for channel in range(MIN_CHANNEL, MAX_CHANNEL + 1):
        entity_id = registry.async_get_entity_id(
            "cover", DOMAIN, f"{serial_number}_{channel}"
        )
        if entity_id is None:
            continue
        entity = registry.async_get(entity_id)
        if entity and entity.config_entry_id is None and entity.name:
            names[channel] = entity.name
    return names


def _dedupe(covers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop covers with a duplicate channel (first one wins)."""
    seen: set[int] = set()
    result = []
    for cover in covers:
        if cover[CONF_CHANNEL] in seen:
            _LOGGER.warning("Duplicate Elero channel in YAML: %s", cover[CONF_NAME])
            continue
        seen.add(cover[CONF_CHANNEL])
        result.append(cover)
    return result


def _cover_schema(defaults: dict[str, Any]) -> dict[Any, Any]:
    """Return the form fields shared by adding and changing a cover."""
    return {
        vol.Required(
            CONF_NAME, default=defaults.get(CONF_NAME, vol.UNDEFINED)
        ): TextSelector(),
        vol.Required(
            CONF_DEVICE_CLASS,
            default=_device_class_to_option(
                defaults.get(CONF_DEVICE_CLASS, DEFAULT_ELERO_DEVICE_CLASS)
            ),
        ): _device_class_selector(),
        vol.Required(
            CONF_SUPPORTED_FEATURES,
            default=list(
                defaults.get(CONF_SUPPORTED_FEATURES, DEFAULT_SUPPORTED_FEATURES)
            ),
        ): _features_selector(),
        vol.Required(
            CONF_INVERT_DIRECTION,
            default=defaults.get(CONF_INVERT_DIRECTION, DEFAULT_INVERT_DIRECTION),
        ): BooleanSelector(),
        **{
            vol.Required(key, default=defaults.get(key, default)): NumberSelector(
                NumberSelectorConfig(
                    min=MIN_TILT_STEP
                    if key == CONF_TILT_STEP
                    else MIN_PROGRAMMED_POSITION,
                    max=MAX_TILT_STEP
                    if key == CONF_TILT_STEP
                    else MAX_PROGRAMMED_POSITION,
                    step=1,
                    unit_of_measurement="ms" if key == CONF_TILT_STEP else "%",
                    mode=NumberSelectorMode.BOX,
                )
            )
            for key, default in COVER_POSITION_SETTINGS.items()
        },
        **{
            vol.Required(key, default=defaults.get(key, default)): NumberSelector(
                NumberSelectorConfig(
                    min=MIN_TRAVEL_TIME,
                    max=MAX_TRAVEL_TIME,
                    step=0.1,
                    unit_of_measurement="s",
                    mode=NumberSelectorMode.BOX,
                )
            )
            for key, default in COVER_TRAVEL_SETTINGS.items()
        },
        **{
            vol.Required(key, default=defaults.get(key, default)): NumberSelector(
                NumberSelectorConfig(
                    # The one up may be 0: the same as down.
                    min=0
                    if key == CONF_TRAVEL_MIDPOINT_UP
                    else MIN_PROGRAMMED_POSITION,
                    max=MAX_PROGRAMMED_POSITION,
                    step=1,
                    unit_of_measurement="%",
                    mode=NumberSelectorMode.BOX,
                )
            )
            for key, default in COVER_TRAVEL_SHAPE_SETTINGS.items()
        },
        vol.Required(
            CONF_TRAVEL_LEARNING,
            default=defaults.get(CONF_TRAVEL_LEARNING, DEFAULT_TRAVEL_LEARNING),
        ): BooleanSelector(),
    }


def _used_channels(entry: ConfigEntry) -> set[int]:
    """Return the channels with a cover or light."""
    return {cover[CONF_CHANNEL] for cover in entry_covers(entry)} | {
        light[CONF_CHANNEL] for light in entry_lights(entry)
    }


def _free_channels(entry: ConfigEntry) -> list[int]:
    """Return the taught channels without a cover or light.

    Without a connection, all channels without a cover or light.
    """
    configured = _used_channels(entry)
    learned: set[int] = set()
    if entry.state is ConfigEntryState.LOADED:
        learned = entry.runtime_data.transmitter.learned_channels
    candidates = sorted(learned) or list(range(MIN_CHANNEL, MAX_CHANNEL + 1))
    return [ch for ch in candidates if ch not in configured]


def _channel_selector(channels: list[int]) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[str(ch) for ch in channels], mode=SelectSelectorMode.DROPDOWN
        )
    )


class CoverSubentryFlow(ConfigSubentryFlow):
    """Add a cover on a free channel, or change one (the channel is fixed).

    Changing is offered on the device page of the cover.
    """

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a cover."""
        entry = self._get_entry()
        if user_input is not None:
            cover = cover_option(
                user_input[CONF_NAME],
                int(user_input[CONF_CHANNEL]),
                _option_to_device_class(user_input[CONF_DEVICE_CLASS]),
                user_input[CONF_SUPPORTED_FEATURES],
            ) | cover_settings(user_input)
            subentry = cover_subentry(cover)
            return self.async_create_entry(
                title=subentry["title"],
                data=subentry["data"],
                unique_id=subentry["unique_id"],
            )

        free = _free_channels(entry)
        if not free:
            return self.async_abort(reason="no_free_channels")
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME): TextSelector(),
                vol.Required(CONF_CHANNEL, default=str(free[0])): _channel_selector(
                    free
                ),
                **{
                    key: value
                    for key, value in _cover_schema({}).items()
                    if key != CONF_NAME
                },
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change name, type, features, positions and tilt step of a cover."""
        entry = self._get_entry()
        subentry = self._get_reconfigure_subentry()
        if user_input is not None:
            settings = cover_settings(user_input)
            data_updates: dict[str, Any] = {
                CONF_DEVICE_CLASS: _option_to_device_class(
                    user_input[CONF_DEVICE_CLASS]
                ),
                CONF_SUPPORTED_FEATURES: user_input[CONF_SUPPORTED_FEATURES],
                **settings,
            }
            # A travel time set by hand starts the learning anew from it.
            for key, samples in (
                (CONF_TRAVEL_TIME_UP, CONF_TRAVEL_SAMPLES_UP),
                (CONF_TRAVEL_TIME_DOWN, CONF_TRAVEL_SAMPLES_DOWN),
            ):
                if settings[key] != subentry.data.get(key, DEFAULT_TRAVEL_TIME):
                    data_updates[samples] = []
            return self.async_update_and_abort(
                entry, subentry, title=user_input[CONF_NAME], data_updates=data_updates
            )
        defaults = {**subentry.data, CONF_NAME: subentry.title}
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(_cover_schema(defaults)),
            description_placeholders={CONF_CHANNEL: str(subentry.data[CONF_CHANNEL])},
        )


class GroupSubentryFlow(ConfigSubentryFlow):
    """Add or change an Elero group (one radio command for several channels)."""

    def _schema(self, entry: ConfigEntry, defaults: dict[str, Any]) -> vol.Schema:
        choices = [
            SelectOptionDict(
                value=str(cover[CONF_CHANNEL]),
                label=f"{cover[CONF_CHANNEL]}: {cover[CONF_NAME]}",
            )
            for cover in entry_covers(entry)
        ]
        return vol.Schema(
            {
                vol.Required(
                    CONF_NAME, default=defaults.get(CONF_NAME, vol.UNDEFINED)
                ): TextSelector(),
                vol.Required(
                    CONF_CHANNELS,
                    default=[str(ch) for ch in defaults.get(CONF_CHANNELS, [])],
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=choices, multiple=True, mode=SelectSelectorMode.LIST
                    )
                ),
                vol.Required(
                    CONF_SUPPORTED_FEATURES,
                    default=list(
                        defaults.get(
                            CONF_SUPPORTED_FEATURES, DEFAULT_SUPPORTED_FEATURES
                        )
                    ),
                ): _features_selector(),
            }
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a group."""
        entry = self._get_entry()
        if len(entry_covers(entry)) < 2:
            return self.async_abort(reason="not_enough_covers")
        errors: dict[str, str] = {}
        if user_input is not None:
            channels = sorted(int(ch) for ch in user_input[CONF_CHANNELS])
            if len(channels) < 2:
                errors[CONF_CHANNELS] = "select_two_channels"
            else:
                subentry = group_subentry(
                    group_option(
                        user_input[CONF_NAME],
                        channels,
                        user_input[CONF_SUPPORTED_FEATURES],
                    )
                )
                return self.async_create_entry(
                    title=subentry["title"], data=subentry["data"]
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self._schema(entry, user_input or {}),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change a group."""
        entry = self._get_entry()
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}
        if user_input is not None:
            channels = sorted(int(ch) for ch in user_input[CONF_CHANNELS])
            if len(channels) < 2:
                errors[CONF_CHANNELS] = "select_two_channels"
            else:
                return self.async_update_and_abort(
                    entry,
                    subentry,
                    title=user_input[CONF_NAME],
                    data_updates={
                        CONF_CHANNELS: channels,
                        CONF_SUPPORTED_FEATURES: user_input[CONF_SUPPORTED_FEATURES],
                    },
                )
        defaults = {**subentry.data, CONF_NAME: subentry.title}
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self._schema(entry, defaults),
            errors=errors,
        )


def _dim_hold_time_selector() -> NumberSelector:
    """Return the selector of the hold time of Dim up / Dim down."""
    return NumberSelector(
        NumberSelectorConfig(
            min=MIN_DIM_HOLD_TIME,
            max=MAX_DIM_HOLD_TIME,
            step=0.1,
            unit_of_measurement="s",
            mode=NumberSelectorMode.BOX,
        )
    )


class LightSubentryFlow(ConfigSubentryFlow):
    """Add a light (switching or dimming receiver), or change one."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a light on a free channel."""
        entry = self._get_entry()
        if user_input is not None:
            subentry = light_subentry(
                light_option(
                    user_input[CONF_NAME],
                    int(user_input[CONF_CHANNEL]),
                    user_input[CONF_DIMMABLE],
                    float(user_input[CONF_DIM_HOLD_TIME]),
                )
            )
            return self.async_create_entry(
                title=subentry["title"],
                data=subentry["data"],
                unique_id=subentry["unique_id"],
            )
        free = _free_channels(entry)
        if not free:
            return self.async_abort(reason="no_free_channels")
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME): TextSelector(),
                vol.Required(CONF_CHANNEL, default=str(free[0])): _channel_selector(
                    free
                ),
                vol.Required(CONF_DIMMABLE, default=False): BooleanSelector(),
                vol.Required(
                    CONF_DIM_HOLD_TIME, default=DEFAULT_DIM_HOLD_TIME
                ): _dim_hold_time_selector(),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change name and dimming of a light (the channel is fixed)."""
        entry = self._get_entry()
        subentry = self._get_reconfigure_subentry()
        if user_input is not None:
            return self.async_update_and_abort(
                entry,
                subentry,
                title=user_input[CONF_NAME],
                data_updates={
                    CONF_DIMMABLE: user_input[CONF_DIMMABLE],
                    CONF_DIM_HOLD_TIME: float(user_input[CONF_DIM_HOLD_TIME]),
                },
            )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME, default=subentry.title): TextSelector(),
                    vol.Required(
                        CONF_DIMMABLE, default=subentry.data.get(CONF_DIMMABLE, False)
                    ): BooleanSelector(),
                    vol.Required(
                        CONF_DIM_HOLD_TIME,
                        default=subentry.data.get(
                            CONF_DIM_HOLD_TIME, DEFAULT_DIM_HOLD_TIME
                        ),
                    ): _dim_hold_time_selector(),
                }
            ),
            description_placeholders={CONF_CHANNEL: str(subentry.data[CONF_CHANNEL])},
        )
