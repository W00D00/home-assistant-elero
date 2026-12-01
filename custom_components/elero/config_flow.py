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
    OptionsFlow,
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
    CONF_DIMMABLE,
    CONF_GROUP_ID,
    CONF_GROUPS,
    CONF_INTERMEDIATE_POSITION,
    CONF_LIGHTS,
    CONF_PARITY,
    CONF_REMOTE_TRANSMITTERS_ADDRESS,
    CONF_SCAN_INTERVAL,
    CONF_STOPBITS,
    CONF_SUPPORTED_FEATURES,
    CONF_TILT_STEP,
    CONF_TRANSMITTER_SERIAL_NUMBER,
    CONF_VENTILATION_POSITION,
    CONF_YAML_IMPORTED,
    CONNECTION_REMOTE,
    CONNECTION_SERIAL,
    DEFAULT_BAUDRATE,
    DEFAULT_BYTESIZE,
    DEFAULT_ELERO_DEVICE_CLASS,
    DEFAULT_INTERMEDIATE_POSITION,
    DEFAULT_PARITY,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_STOPBITS,
    DEFAULT_SUPPORTED_FEATURES,
    DEFAULT_TILT_STEP,
    DEFAULT_VENTILATION_POSITION,
    DOMAIN,
    ELERO_COVER_DEVICE_CLASSES,
    MAX_CHANNEL,
    MAX_PROGRAMMED_POSITION,
    MAX_SCAN_INTERVAL,
    MAX_TILT_STEP,
    MIN_CHANNEL,
    MIN_PROGRAMMED_POSITION,
    MIN_SCAN_INTERVAL,
    MIN_TILT_STEP,
    SUPPORTED_FEATURES,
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


def cover_settings(user_input: dict[str, Any]) -> dict[str, int]:
    """Return the position and tilt step settings of a cover form as int."""
    return {
        key: int(user_input.get(key, default))
        for key, default in COVER_POSITION_SETTINGS.items()
    }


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


def light_option(name: str, channel: int, dimmable: bool = False) -> dict[str, Any]:
    """Build the stored options of a light."""
    return {CONF_CHANNEL: channel, CONF_NAME: name, CONF_DIMMABLE: dimmable}


def entry_options(
    covers: list[dict[str, Any]],
    groups: list[dict[str, Any]] | None = None,
    scan_interval: int | None = None,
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
    if scan_interval is not None:
        options[CONF_SCAN_INTERVAL] = scan_interval
    if lights:
        options[CONF_LIGHTS] = sorted(lights, key=lambda light: light[CONF_CHANNEL])
    return options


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

    VERSION = 2

    def __init__(self) -> None:
        """Initialize the flow."""
        self._discovered: dict[str, Any] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> EleroOptionsFlow:
        """Return the flow to manage covers and groups."""
        return EleroOptionsFlow()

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
            options=entry_options(covers),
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
                options=entry_options(covers),
            )

        if entry.data.get(CONF_YAML_IMPORTED):
            return self.async_abort(reason="already_configured")

        existing = list(entry.options.get(CONF_COVERS, []))
        configured = {cover[CONF_CHANNEL] for cover in existing}
        new = [cover for cover in covers if cover[CONF_CHANNEL] not in configured]
        self.hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, CONF_YAML_IMPORTED: True},
            options=entry_options(
                existing + new, list(entry.options.get(CONF_GROUPS, []))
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
    }


class EleroOptionsFlow(OptionsFlow):
    """Manage the covers, Elero groups and lights of a transmitter.

    Each cover, group and light is a device of its own, connected via the
    transmitter device. The entry is reloaded when the options change.
    """

    def __init__(self) -> None:
        """Initialize the flow."""
        self._covers: list[dict[str, Any]] = []
        self._groups: list[dict[str, Any]] = []
        self._lights: list[dict[str, Any]] = []
        self._selected: Any = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose what to change."""
        options = self.config_entry.options
        self._covers = [dict(cover) for cover in options.get(CONF_COVERS, [])]
        self._groups = [dict(group) for group in options.get(CONF_GROUPS, [])]
        self._lights = [dict(light) for light in options.get(CONF_LIGHTS, [])]
        menu = ["add_cover"]
        if self._covers:
            menu += ["edit_cover", "remove_covers"]
        if len(self._covers) >= 2:
            menu.append("add_group")
        if self._groups:
            menu += ["edit_group", "remove_groups"]
        menu.append("add_light")
        if self._lights:
            menu += ["edit_light", "remove_lights"]
        menu.append("polling")
        return self.async_show_menu(step_id="init", menu_options=menu)

    @callback
    def _save(self, scan_interval: int | None = None) -> ConfigFlowResult:
        if scan_interval is None:
            scan_interval = self.config_entry.options.get(CONF_SCAN_INTERVAL)
        return self.async_create_entry(
            data=entry_options(self._covers, self._groups, scan_interval, self._lights)
        )

    async def async_step_polling(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set how often the receivers are polled."""
        if user_input is not None:
            return self._save(int(user_input[CONF_SCAN_INTERVAL]))
        current = self.config_entry.options.get(
            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
        )
        schema = vol.Schema(
            {
                vol.Required(CONF_SCAN_INTERVAL, default=current): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL,
                        max=MAX_SCAN_INTERVAL,
                        step=1,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="polling", data_schema=schema)

    def _cover_choices(self) -> list[SelectOptionDict]:
        return [
            SelectOptionDict(
                value=str(cover[CONF_CHANNEL]),
                label=f"{cover[CONF_CHANNEL]}: {cover[CONF_NAME]}",
            )
            for cover in sorted(self._covers, key=lambda c: c[CONF_CHANNEL])
        ]

    def _group_choices(self) -> list[SelectOptionDict]:
        return [
            SelectOptionDict(value=group[CONF_GROUP_ID], label=group[CONF_NAME])
            for group in self._groups
        ]

    def _free_channels(self) -> list[int]:
        """Return the taught channels without a cover or light."""
        configured = {cover[CONF_CHANNEL] for cover in self._covers} | {
            light[CONF_CHANNEL] for light in self._lights
        }
        learned: set[int] = set()
        if self.config_entry.state is ConfigEntryState.LOADED:
            learned = self.config_entry.runtime_data.transmitter.learned_channels
        candidates = sorted(learned) or list(range(MIN_CHANNEL, MAX_CHANNEL + 1))
        return [ch for ch in candidates if ch not in configured]

    async def async_step_add_cover(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add a cover on a free channel."""
        if user_input is not None:
            self._covers.append(
                cover_option(
                    user_input[CONF_NAME],
                    int(user_input[CONF_CHANNEL]),
                    _option_to_device_class(user_input[CONF_DEVICE_CLASS]),
                    user_input[CONF_SUPPORTED_FEATURES],
                )
                | cover_settings(user_input)
            )
            return self._save()

        free = self._free_channels()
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
                **{
                    key: value
                    for key, value in _cover_schema({}).items()
                    if key != CONF_NAME
                },
            }
        )
        return self.async_show_form(step_id="add_cover", data_schema=schema)

    async def async_step_edit_cover(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the cover to change."""
        if user_input is not None:
            self._selected = int(user_input[CONF_CHANNEL])
            return await self.async_step_cover_details()
        return self.async_show_form(
            step_id="edit_cover",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CHANNEL): SelectSelector(
                        SelectSelectorConfig(
                            options=self._cover_choices(),
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
        )

    async def async_step_cover_details(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change name, type and features of a cover (the channel is fixed)."""
        cover = next(c for c in self._covers if c[CONF_CHANNEL] == self._selected)
        if user_input is not None:
            cover.update(
                {
                    CONF_NAME: user_input[CONF_NAME],
                    CONF_DEVICE_CLASS: _option_to_device_class(
                        user_input[CONF_DEVICE_CLASS]
                    ),
                    CONF_SUPPORTED_FEATURES: user_input[CONF_SUPPORTED_FEATURES],
                    **cover_settings(user_input),
                }
            )
            return self._save()
        return self.async_show_form(
            step_id="cover_details",
            data_schema=vol.Schema(_cover_schema(cover)),
            description_placeholders={CONF_CHANNEL: str(cover[CONF_CHANNEL])},
        )

    async def async_step_remove_covers(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Remove covers; groups keep their remaining members."""
        if user_input is not None:
            removed = {int(ch) for ch in user_input[CONF_CHANNELS]}
            self._covers = [c for c in self._covers if c[CONF_CHANNEL] not in removed]
            groups = []
            for group in self._groups:
                channels = [ch for ch in group[CONF_CHANNELS] if ch not in removed]
                if len(channels) >= 2:
                    groups.append({**group, CONF_CHANNELS: channels})
            self._groups = groups
            return self._save()
        return self.async_show_form(
            step_id="remove_covers",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CHANNELS, default=[]): SelectSelector(
                        SelectSelectorConfig(
                            options=self._cover_choices(),
                            multiple=True,
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    def _group_schema(self, defaults: dict[str, Any]) -> vol.Schema:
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
                        options=self._cover_choices(),
                        multiple=True,
                        mode=SelectSelectorMode.LIST,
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

    async def async_step_add_group(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add an Elero group (one radio command for several channels)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            channels = sorted(int(ch) for ch in user_input[CONF_CHANNELS])
            if len(channels) < 2:
                errors[CONF_CHANNELS] = "select_two_channels"
            else:
                self._groups.append(
                    group_option(
                        user_input[CONF_NAME],
                        channels,
                        user_input[CONF_SUPPORTED_FEATURES],
                    )
                )
                return self._save()
        return self.async_show_form(
            step_id="add_group",
            data_schema=self._group_schema(user_input or {}),
            errors=errors,
        )

    async def async_step_edit_group(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the group to change."""
        if user_input is not None:
            self._selected = user_input[CONF_GROUP_ID]
            return await self.async_step_group_details()
        return self.async_show_form(
            step_id="edit_group",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_GROUP_ID): SelectSelector(
                        SelectSelectorConfig(
                            options=self._group_choices(),
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
        )

    async def async_step_group_details(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change a group."""
        group = next(g for g in self._groups if g[CONF_GROUP_ID] == self._selected)
        errors: dict[str, str] = {}
        if user_input is not None:
            channels = sorted(int(ch) for ch in user_input[CONF_CHANNELS])
            if len(channels) < 2:
                errors[CONF_CHANNELS] = "select_two_channels"
            else:
                group.update(
                    {
                        CONF_NAME: user_input[CONF_NAME],
                        CONF_CHANNELS: channels,
                        CONF_SUPPORTED_FEATURES: user_input[CONF_SUPPORTED_FEATURES],
                    }
                )
                return self._save()
        return self.async_show_form(
            step_id="group_details",
            data_schema=self._group_schema(group),
            errors=errors,
        )

    async def async_step_remove_groups(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Remove groups."""
        if user_input is not None:
            removed = set(user_input[CONF_GROUPS])
            self._groups = [g for g in self._groups if g[CONF_GROUP_ID] not in removed]
            return self._save()
        return self.async_show_form(
            step_id="remove_groups",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_GROUPS, default=[]): SelectSelector(
                        SelectSelectorConfig(
                            options=self._group_choices(),
                            multiple=True,
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    # Lights ---------------------------------------------------------------

    def _light_choices(self) -> list[SelectOptionDict]:
        return [
            SelectOptionDict(
                value=str(light[CONF_CHANNEL]),
                label=f"{light[CONF_CHANNEL]}: {light[CONF_NAME]}",
            )
            for light in sorted(self._lights, key=lambda li: li[CONF_CHANNEL])
        ]

    async def async_step_add_light(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add a light (switching or dimming receiver) on a free channel."""
        if user_input is not None:
            self._lights.append(
                light_option(
                    user_input[CONF_NAME],
                    int(user_input[CONF_CHANNEL]),
                    user_input[CONF_DIMMABLE],
                )
            )
            return self._save()

        free = self._free_channels()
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
                vol.Required(CONF_DIMMABLE, default=False): BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="add_light", data_schema=schema)

    async def async_step_edit_light(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the light to change."""
        if user_input is not None:
            self._selected = int(user_input[CONF_CHANNEL])
            return await self.async_step_light_details()
        return self.async_show_form(
            step_id="edit_light",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CHANNEL): SelectSelector(
                        SelectSelectorConfig(
                            options=self._light_choices(),
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
        )

    async def async_step_light_details(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change name and dimming of a light (the channel is fixed)."""
        light = next(li for li in self._lights if li[CONF_CHANNEL] == self._selected)
        if user_input is not None:
            light.update(
                {
                    CONF_NAME: user_input[CONF_NAME],
                    CONF_DIMMABLE: user_input[CONF_DIMMABLE],
                }
            )
            return self._save()
        return self.async_show_form(
            step_id="light_details",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME, default=light[CONF_NAME]): TextSelector(),
                    vol.Required(
                        CONF_DIMMABLE, default=light.get(CONF_DIMMABLE, False)
                    ): BooleanSelector(),
                }
            ),
            description_placeholders={CONF_CHANNEL: str(light[CONF_CHANNEL])},
        )

    async def async_step_remove_lights(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Remove lights."""
        if user_input is not None:
            removed = {int(ch) for ch in user_input[CONF_LIGHTS]}
            self._lights = [
                li for li in self._lights if li[CONF_CHANNEL] not in removed
            ]
            return self._save()
        return self.async_show_form(
            step_id="remove_lights",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_LIGHTS, default=[]): SelectSelector(
                        SelectSelectorConfig(
                            options=self._light_choices(),
                            multiple=True,
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )
