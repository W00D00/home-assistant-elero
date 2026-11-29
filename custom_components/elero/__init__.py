"""Support for Elero electrical drives."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config import config_per_platform
from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.const import CONF_NAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    issue_registry as ir,
)
from homeassistant.helpers.typing import ConfigType

from .const import (
    CONF_BAUDRATE,
    CONF_BYTESIZE,
    CONF_CHANNEL,
    CONF_CONNECTION,
    CONF_COVERS,
    CONF_DEVICE_PATH,
    CONF_PARITY,
    CONF_REMOTE_TRANSMITTERS,
    CONF_REMOTE_TRANSMITTERS_ADDRESS,
    CONF_STOPBITS,
    CONF_SUPPORTED_FEATURES,
    CONF_TRANSMITTER_SERIAL_NUMBER,
    CONF_TRANSMITTERS,
    CONNECTION_REMOTE,
    CONNECTION_SERIAL,
    DEFAULT_BAUDRATE,
    DEFAULT_BYTESIZE,
    DEFAULT_PARITY,
    DEFAULT_STOPBITS,
    DOMAIN,
    MANUFACTURER,
    SUBENTRY_COVER,
    SUBENTRY_GROUP,
    TRANSMITTER_MODEL,
)
from .transmitter import (
    EleroError,
    EleroRemoteTransmitter,
    EleroTransmitter,
    discover_sticks,
)

__version__ = "4.0.0"

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.COVER]

ELERO_TRANSMITTER_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_TRANSMITTER_SERIAL_NUMBER): cv.string,
        vol.Optional(CONF_DEVICE_PATH): cv.string,
        vol.Optional(CONF_BAUDRATE, default=DEFAULT_BAUDRATE): cv.positive_int,
        vol.Optional(CONF_BYTESIZE, default=DEFAULT_BYTESIZE): cv.positive_int,
        vol.Optional(CONF_PARITY, default=DEFAULT_PARITY): cv.string,
        vol.Optional(CONF_STOPBITS, default=DEFAULT_STOPBITS): cv.positive_int,
    }
)

ELERO_REMOTE_TRANSMITTER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_TRANSMITTER_SERIAL_NUMBER): cv.string,
        vol.Required(CONF_REMOTE_TRANSMITTERS_ADDRESS): cv.string,
    }
)

# Legacy YAML configuration; it is imported into config entries.
CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Any(
            None,
            vol.Schema(
                {
                    vol.Optional(CONF_TRANSMITTERS): [ELERO_TRANSMITTER_SCHEMA],
                    vol.Optional(CONF_REMOTE_TRANSMITTERS): [
                        ELERO_REMOTE_TRANSMITTER_SCHEMA
                    ],
                }
            ),
        ),
    },
    extra=vol.ALLOW_EXTRA,
)


@dataclass
class EleroRuntimeData:
    """Runtime data of an Elero config entry."""

    transmitter: EleroTransmitter
    # Device registry ID of the transmitter (hub) device.
    hub_device_id: str
    # Cover entities by channel, used by group entities.
    covers: dict[int, Any] = field(default_factory=dict)


type EleroConfigEntry = ConfigEntry[EleroRuntimeData]


def create_transmitter(data: dict[str, Any]) -> EleroTransmitter:
    """Create a transmitter object from config entry data."""
    serial_number = data[CONF_TRANSMITTER_SERIAL_NUMBER]
    if data.get(CONF_CONNECTION) == CONNECTION_REMOTE:
        return EleroRemoteTransmitter(
            serial_number, data[CONF_REMOTE_TRANSMITTERS_ADDRESS]
        )
    return EleroTransmitter(
        data[CONF_DEVICE_PATH],
        serial_number,
        data.get(CONF_BAUDRATE, DEFAULT_BAUDRATE),
        data.get(CONF_BYTESIZE, DEFAULT_BYTESIZE),
        data.get(CONF_PARITY, DEFAULT_PARITY),
        data.get(CONF_STOPBITS, DEFAULT_STOPBITS),
    )


def _connect(data: dict[str, Any]) -> EleroTransmitter:
    """Connect to the transmitter (blocking).

    For local sticks the device path is re-resolved by serial number if the
    stored path no longer works (e.g. /dev/ttyUSB0 became /dev/ttyUSB1).
    """
    transmitter = create_transmitter(data)
    try:
        transmitter.connect()
    except EleroError:
        if data.get(CONF_CONNECTION) == CONNECTION_REMOTE:
            raise
        for stick in discover_sticks():
            if stick.serial_number == data[CONF_TRANSMITTER_SERIAL_NUMBER]:
                transmitter = create_transmitter({**data, CONF_DEVICE_PATH: stick.path})
                transmitter.connect()
                return transmitter
        raise
    return transmitter


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Import a legacy YAML configuration into config entries."""
    imports, problems = await _async_collect_yaml_imports(hass, config)
    if not imports and not problems:
        return True

    for import_data in imports:
        hass.async_create_task(
            hass.config_entries.flow.async_init(
                DOMAIN, context={"source": SOURCE_IMPORT}, data=import_data
            )
        )

    if problems:
        # Removing the YAML now would lose configuration.
        ir.async_delete_issue(hass, DOMAIN, "deprecated_yaml")
        ir.async_create_issue(
            hass,
            DOMAIN,
            "yaml_import_incomplete",
            is_fixable=False,
            issue_domain=DOMAIN,
            severity=ir.IssueSeverity.ERROR,
            translation_key="yaml_import_incomplete",
            translation_placeholders={
                "domain": DOMAIN,
                "problems": "\n".join(f"- {problem}" for problem in problems),
            },
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, "yaml_import_incomplete")
        ir.async_create_issue(
            hass,
            DOMAIN,
            "deprecated_yaml",
            is_fixable=False,
            issue_domain=DOMAIN,
            severity=ir.IssueSeverity.WARNING,
            translation_key="deprecated_yaml",
            translation_placeholders={"domain": DOMAIN},
        )
    return True


async def _async_collect_yaml_imports(
    hass: HomeAssistant, config: ConfigType
) -> tuple[list[dict[str, Any]], list[str]]:
    """Build one import payload per transmitter from the YAML configuration.

    Returns the import payloads and a list of problems (parts of the YAML that
    could not be imported).
    """
    # Deferred import to avoid loading the cover platform at integration import.
    from .cover import COVER_SCHEMA  # noqa: PLC0415

    has_domain_config = DOMAIN in config
    domain_config = config.get(DOMAIN) or {}

    problems: list[str] = []
    covers: list[dict[str, Any]] = []
    for platform, platform_config in config_per_platform(config, Platform.COVER):
        if platform != DOMAIN:
            continue
        for key, cover_config in (platform_config.get(CONF_COVERS) or {}).items():
            try:
                cover = COVER_SCHEMA(cover_config)
            except vol.Invalid as err:
                problems.append(f"Invalid cover '{key}': {err}")
                continue
            covers.append(
                {
                    CONF_TRANSMITTER_SERIAL_NUMBER: cover[
                        CONF_TRANSMITTER_SERIAL_NUMBER
                    ],
                    CONF_NAME: cover[CONF_NAME],
                    CONF_CHANNEL: cover[CONF_CHANNEL],
                    "device_class": cover["device_class"],
                    CONF_SUPPORTED_FEATURES: cover[CONF_SUPPORTED_FEATURES],
                }
            )

    if not has_domain_config and not covers and not problems:
        return [], []

    transmitters: dict[str, dict[str, Any]] = {}
    unresolved: list[dict[str, Any]] = []
    for conf in domain_config.get(CONF_TRANSMITTERS) or []:
        data = {
            CONF_CONNECTION: CONNECTION_SERIAL,
            CONF_BAUDRATE: conf[CONF_BAUDRATE],
            CONF_BYTESIZE: conf[CONF_BYTESIZE],
            CONF_PARITY: conf[CONF_PARITY],
            CONF_STOPBITS: conf[CONF_STOPBITS],
        }
        if CONF_TRANSMITTER_SERIAL_NUMBER in conf:
            data[CONF_TRANSMITTER_SERIAL_NUMBER] = conf[CONF_TRANSMITTER_SERIAL_NUMBER]
        if CONF_DEVICE_PATH in conf:
            data[CONF_DEVICE_PATH] = conf[CONF_DEVICE_PATH]
        if CONF_TRANSMITTER_SERIAL_NUMBER in data:
            transmitters[data[CONF_TRANSMITTER_SERIAL_NUMBER]] = data
        else:
            unresolved.append(data)

    for conf in domain_config.get(CONF_REMOTE_TRANSMITTERS) or []:
        transmitters[conf[CONF_TRANSMITTER_SERIAL_NUMBER]] = {
            CONF_CONNECTION: CONNECTION_REMOTE,
            CONF_TRANSMITTER_SERIAL_NUMBER: conf[CONF_TRANSMITTER_SERIAL_NUMBER],
            CONF_REMOTE_TRANSMITTERS_ADDRESS: conf[CONF_REMOTE_TRANSMITTERS_ADDRESS],
        }

    # Resolve device paths of local sticks (the legacy code auto-discovered them).
    sticks = await hass.async_add_executor_job(discover_sticks)
    for stick in sticks:
        data = transmitters.get(stick.serial_number)
        if data is None:
            # The legacy integration used every discovered stick.
            data = transmitters[stick.serial_number] = {
                CONF_CONNECTION: CONNECTION_SERIAL,
                CONF_TRANSMITTER_SERIAL_NUMBER: stick.serial_number,
                CONF_BAUDRATE: DEFAULT_BAUDRATE,
                CONF_BYTESIZE: DEFAULT_BYTESIZE,
                CONF_PARITY: DEFAULT_PARITY,
                CONF_STOPBITS: DEFAULT_STOPBITS,
            }
        if data[CONF_CONNECTION] == CONNECTION_SERIAL:
            data.setdefault(CONF_DEVICE_PATH, stick.path)

    problems.extend(
        f"Transmitter '{data.get(CONF_DEVICE_PATH)}' has no serial number, "
        "please add it in the UI"
        for data in unresolved
    )

    imports: list[dict[str, Any]] = []
    for serial_number, data in transmitters.items():
        if data[CONF_CONNECTION] == CONNECTION_SERIAL and CONF_DEVICE_PATH not in data:
            problems.append(
                f"Transmitter '{serial_number}' was not found (is the stick "
                "plugged in?)"
            )
            continue
        data[CONF_COVERS] = [
            cover
            for cover in covers
            if cover[CONF_TRANSMITTER_SERIAL_NUMBER] == serial_number
        ]
        imports.append(data)

    known = set(transmitters)
    for cover in covers:
        if cover[CONF_TRANSMITTER_SERIAL_NUMBER] not in known:
            problems.append(
                f"Cover '{cover[CONF_NAME]}' references the unknown transmitter "
                f"'{cover[CONF_TRANSMITTER_SERIAL_NUMBER]}'"
            )
    for problem in problems:
        _LOGGER.error("Elero YAML import: %s", problem)
    return imports, problems


async def async_setup_entry(hass: HomeAssistant, entry: EleroConfigEntry) -> bool:
    """Set up an Elero transmitter from a config entry."""
    try:
        transmitter = await hass.async_add_executor_job(_connect, dict(entry.data))
    except EleroError as err:
        raise ConfigEntryNotReady(str(err)) from err

    device_registry = dr.async_get(hass)
    hub = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, transmitter.serial_number)},
        manufacturer=MANUFACTURER,
        model=TRANSMITTER_MODEL,
        name=entry.title,
        serial_number=transmitter.serial_number,
    )
    entry.runtime_data = EleroRuntimeData(transmitter=transmitter, hub_device_id=hub.id)

    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        await hass.async_add_executor_job(transmitter.close_serial)
        raise
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: EleroConfigEntry) -> None:
    """Reload the entry when subentries or options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: EleroConfigEntry) -> bool:
    """Unload an Elero config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await hass.async_add_executor_job(entry.runtime_data.transmitter.close_serial)
    return unloaded


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: EleroConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow removing orphaned cover and group devices from the UI."""
    configured = {(DOMAIN, entry.unique_id)}
    for sub in entry.subentries.values():
        if sub.subentry_type == SUBENTRY_COVER:
            configured.add((DOMAIN, f"{entry.unique_id}_{sub.data[CONF_CHANNEL]}"))
        elif sub.subentry_type == SUBENTRY_GROUP:
            configured.add((DOMAIN, f"{entry.unique_id}_group_{sub.subentry_id}"))
    return not device_entry.identifiers & configured
