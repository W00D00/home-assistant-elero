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
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)
from homeassistant.helpers.service_info.usb import UsbServiceInfo

from .const import (
    CONF_BAUDRATE,
    CONF_BYTESIZE,
    CONF_CHANNEL,
    CONF_CHANNELS,
    CONF_CONNECTION,
    CONF_COVERS,
    CONF_DEVICE_PATH,
    CONF_PARITY,
    CONF_REMOTE_TRANSMITTERS_ADDRESS,
    CONF_STOPBITS,
    CONF_SUPPORTED_FEATURES,
    CONF_TRANSMITTER_SERIAL_NUMBER,
    CONF_YAML_IMPORTED,
    CONNECTION_REMOTE,
    CONNECTION_SERIAL,
    DEFAULT_BAUDRATE,
    DEFAULT_BYTESIZE,
    DEFAULT_ELERO_DEVICE_CLASS,
    DEFAULT_PARITY,
    DEFAULT_STOPBITS,
    DEFAULT_SUPPORTED_FEATURES,
    DOMAIN,
    ELERO_COVER_DEVICE_CLASSES,
    MAX_CHANNEL,
    MIN_CHANNEL,
    SUBENTRY_COVER,
    SUBENTRY_GROUP,
    SUPPORTED_FEATURES,
)
from .transmitter import EleroError, list_serial_ports

_LOGGER = logging.getLogger(__name__)

CONF_ADD_CHANNELS = "add_channels"


def transmitter_title(serial_number: str) -> str:
    """Return the config entry title of a transmitter."""
    return f"Elero Transmitter {serial_number}"


def cover_subentry(
    name: str,
    channel: int,
    device_class: str = DEFAULT_ELERO_DEVICE_CLASS,
    supported_features: list[str] | None = None,
) -> ConfigSubentryData:
    """Build the subentry data of a cover."""
    return ConfigSubentryData(
        data={
            CONF_CHANNEL: channel,
            CONF_DEVICE_CLASS: device_class,
            CONF_SUPPORTED_FEATURES: list(
                supported_features or DEFAULT_SUPPORTED_FEATURES
            ),
        },
        subentry_type=SUBENTRY_COVER,
        title=name,
        unique_id=cover_unique_id(channel),
    )


def cover_unique_id(channel: int) -> str:
    """Return the subentry unique ID of a cover channel."""
    return f"channel_{channel}"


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

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._discovered: dict[str, Any] = {}

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return the subentry types of this integration."""
        return {SUBENTRY_COVER: CoverSubentryFlow, SUBENTRY_GROUP: GroupSubentryFlow}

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

        subentries = (
            [cover_subentry(f"Channel {ch}", ch) for ch in sorted(channels)]
            if add_channels
            else []
        )
        return self.async_create_entry(
            title=transmitter_title(serial_number), data=data, subentries=subentries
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
        covers = data.pop(CONF_COVERS, [])
        serial_number = data[CONF_TRANSMITTER_SERIAL_NUMBER]
        custom_names = _legacy_custom_names(self.hass, serial_number)
        subentries = [
            cover_subentry(
                custom_names.get(cover[CONF_CHANNEL], cover[CONF_NAME]),
                cover[CONF_CHANNEL],
                cover[CONF_DEVICE_CLASS],
                cover[CONF_SUPPORTED_FEATURES],
            )
            for cover in covers
        ]

        await self.async_set_unique_id(serial_number, raise_on_progress=False)
        entry = self.hass.config_entries.async_entry_for_domain_unique_id(
            DOMAIN, serial_number
        )
        if entry is None:
            subentries = _dedupe(subentries)
            _move_custom_names_to_devices(
                self.hass, serial_number, custom_names, subentries
            )
            return self.async_create_entry(
                title=transmitter_title(serial_number),
                data=data,
                subentries=subentries,
            )

        if entry.data.get(CONF_YAML_IMPORTED):
            return self.async_abort(reason="already_configured")

        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_YAML_IMPORTED: True}
        )
        existing = {sub.unique_id for sub in entry.subentries.values()}
        new = [sub for sub in _dedupe(subentries) if sub["unique_id"] not in existing]
        _move_custom_names_to_devices(self.hass, serial_number, custom_names, new)
        for sub in new:
            self.hass.config_entries.async_add_subentry(
                entry,
                ConfigSubentry(
                    data=sub["data"],
                    subentry_type=sub["subentry_type"],
                    title=sub["title"],
                    unique_id=sub["unique_id"],
                ),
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
    """Return the names users gave legacy (YAML) cover entities, by channel."""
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


def _move_custom_names_to_devices(
    hass: HomeAssistant,
    serial_number: str,
    custom_names: dict[int, str],
    subentries: list[ConfigSubentryData],
) -> None:
    """Clear the entity names that become the device (subentry) names.

    The entities use the device name. A name kept on the entity would be
    appended to the device name ("<device> <entity name>").
    """
    registry = er.async_get(hass)
    for sub in subentries:
        channel = sub["data"][CONF_CHANNEL]
        if channel not in custom_names:
            continue
        entity_id = registry.async_get_entity_id(
            "cover", DOMAIN, f"{serial_number}_{channel}"
        )
        if entity_id is not None:
            registry.async_update_entity(entity_id, name=None)


def _dedupe(subentries: list[ConfigSubentryData]) -> list[ConfigSubentryData]:
    """Drop subentries with a duplicate unique ID (first one wins)."""
    seen: set[str | None] = set()
    result = []
    for sub in subentries:
        if sub["unique_id"] in seen:
            _LOGGER.warning("Duplicate Elero channel in YAML: %s", sub["title"])
            continue
        seen.add(sub["unique_id"])
        result.append(sub)
    return result


def _configured_channels(entry: ConfigEntry) -> dict[int, str]:
    """Return configured cover channels mapped to their titles."""
    return {
        sub.data[CONF_CHANNEL]: sub.title
        for sub in entry.subentries.values()
        if sub.subentry_type == SUBENTRY_COVER
    }


class CoverSubentryFlow(ConfigSubentryFlow):
    """Add or change a cover on a transmitter channel."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a cover."""
        entry = self._get_entry()
        configured = _configured_channels(entry)

        if user_input is not None:
            channel = int(user_input[CONF_CHANNEL])
            return self.async_create_entry(
                title=user_input[CONF_NAME],
                data={
                    CONF_CHANNEL: channel,
                    CONF_DEVICE_CLASS: _option_to_device_class(
                        user_input[CONF_DEVICE_CLASS]
                    ),
                    CONF_SUPPORTED_FEATURES: user_input[CONF_SUPPORTED_FEATURES],
                },
                unique_id=cover_unique_id(channel),
            )

        learned: set[int] = set()
        if entry.state is ConfigEntryState.LOADED:
            learned = entry.runtime_data.transmitter.learned_channels
        candidates = sorted(learned) or list(range(MIN_CHANNEL, MAX_CHANNEL + 1))
        free = [ch for ch in candidates if ch not in configured]
        if not free:
            return self.async_abort(reason="no_free_channels")

        schema = vol.Schema(
            {
                vol.Required(CONF_NAME): TextSelector(),
                vol.Required(CONF_CHANNEL, default=str(free[0])): SelectSelector(
                    SelectSelectorConfig(
                        options=[str(ch) for ch in free],
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_DEVICE_CLASS,
                    default=_device_class_to_option(DEFAULT_ELERO_DEVICE_CLASS),
                ): _device_class_selector(),
                vol.Required(
                    CONF_SUPPORTED_FEATURES, default=DEFAULT_SUPPORTED_FEATURES
                ): _features_selector(),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change name, type and features of a cover (the channel is fixed)."""
        entry = self._get_entry()
        subentry = self._get_reconfigure_subentry()

        if user_input is not None:
            return self.async_update_and_abort(
                entry,
                subentry,
                title=user_input[CONF_NAME],
                data_updates={
                    CONF_DEVICE_CLASS: _option_to_device_class(
                        user_input[CONF_DEVICE_CLASS]
                    ),
                    CONF_SUPPORTED_FEATURES: user_input[CONF_SUPPORTED_FEATURES],
                },
            )

        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=subentry.title): TextSelector(),
                vol.Required(
                    CONF_DEVICE_CLASS,
                    default=_device_class_to_option(
                        subentry.data.get(CONF_DEVICE_CLASS, DEFAULT_ELERO_DEVICE_CLASS)
                    ),
                ): _device_class_selector(),
                vol.Required(
                    CONF_SUPPORTED_FEATURES,
                    default=list(subentry.data[CONF_SUPPORTED_FEATURES]),
                ): _features_selector(),
            }
        )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=schema,
            description_placeholders={CONF_CHANNEL: str(subentry.data[CONF_CHANNEL])},
        )


class GroupSubentryFlow(ConfigSubentryFlow):
    """Add or change an Elero group (one radio command for several channels)."""

    def _schema(
        self, entry: ConfigEntry, defaults: dict[str, Any] | None = None
    ) -> vol.Schema:
        defaults = defaults or {}
        options = [
            SelectOptionDict(value=str(ch), label=f"{ch}: {title}")
            for ch, title in sorted(_configured_channels(entry).items())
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
                        options=options, multiple=True, mode=SelectSelectorMode.LIST
                    )
                ),
                vol.Required(
                    CONF_SUPPORTED_FEATURES,
                    default=defaults.get(
                        CONF_SUPPORTED_FEATURES, DEFAULT_SUPPORTED_FEATURES
                    ),
                ): _features_selector(),
            }
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a group."""
        entry = self._get_entry()
        if len(_configured_channels(entry)) < 2:
            return self.async_abort(reason="not_enough_covers")

        errors: dict[str, str] = {}
        if user_input is not None:
            channels = sorted(int(ch) for ch in user_input[CONF_CHANNELS])
            if len(channels) < 2:
                errors[CONF_CHANNELS] = "select_two_channels"
            else:
                return self.async_create_entry(
                    title=user_input[CONF_NAME],
                    data={
                        CONF_CHANNELS: channels,
                        CONF_SUPPORTED_FEATURES: user_input[CONF_SUPPORTED_FEATURES],
                    },
                )
        return self.async_show_form(
            step_id="user", data_schema=self._schema(entry), errors=errors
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
                    data={
                        CONF_CHANNELS: channels,
                        CONF_SUPPORTED_FEATURES: user_input[CONF_SUPPORTED_FEATURES],
                    },
                )
        defaults = {CONF_NAME: subentry.title, **subentry.data}
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self._schema(entry, defaults),
            errors=errors,
        )
