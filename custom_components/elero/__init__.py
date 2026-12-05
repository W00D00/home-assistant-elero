"""Support for Elero electrical drives."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from typing import Any

import voluptuous as vol

from homeassistant.components.cover import DOMAIN as COVER_DOMAIN
from homeassistant.config import config_per_platform
from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry, ConfigSubentry
from homeassistant.const import CONF_DEVICE_CLASS, CONF_NAME, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
    service,
)
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.typing import ConfigType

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
    CONF_LIGHTS,
    CONF_PARITY,
    CONF_REMOTE_TRANSMITTERS,
    CONF_REMOTE_TRANSMITTERS_ADDRESS,
    CONF_SCAN_INTERVAL,
    CONF_STOPBITS,
    CONF_SUBENTRY_ID,
    CONF_SUPPORTED_FEATURES,
    CONF_TRANSMITTER_SERIAL_NUMBER,
    CONF_TRANSMITTERS,
    CONF_TRAVEL_SAMPLES_DOWN,
    CONF_TRAVEL_SAMPLES_UP,
    CONF_TRAVEL_TIME_DOWN,
    CONF_TRAVEL_TIME_UP,
    CONNECTION_REMOTE,
    CONNECTION_SERIAL,
    DEFAULT_BAUDRATE,
    DEFAULT_BYTESIZE,
    DEFAULT_ELERO_DEVICE_CLASS,
    DEFAULT_PARITY,
    DEFAULT_STOPBITS,
    DEVICE_NAME,
    DOMAIN,
    MANUFACTURER,
    POSITION_BUTTON_KEYS,
    SERVICE_TILT_STEP,
    SUBENTRY_COVER,
    SUBENTRY_GROUP,
    TILT_STEP_SCHEMA,
    TRANSMITTER_MODEL,
    button_unique_id,
    cover_unique_id,
    entry_covers,
    entry_groups,
    entry_lights,
    group_unique_id,
    light_model,
    light_unique_id,
    receiver_device_info,
)
from .coordinator import EleroCoordinator
from .transmitter import (
    PRIORITY_INFO,
    EleroError,
    EleroRemoteTransmitter,
    EleroTransmitter,
    discover_sticks,
)

__version__ = "4.15.2"

_LOGGER = logging.getLogger(__name__)

# How often the channels taught to the stick are read again, so a channel
# that was lost (e.g. after a power cut) or taught again is noticed without
# a restart.
CHANNEL_CHECK_INTERVAL = timedelta(hours=1)
ISSUE_CHANNELS_NOT_TAUGHT = "channels_not_taught"

PLATFORMS = [Platform.BUTTON, Platform.COVER, Platform.LIGHT, Platform.SENSOR]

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
    # Polls the covers and lights of the transmitter.
    coordinator: EleroCoordinator
    # Cover entities by channel, used by group entities.
    covers: dict[int, Any] = field(default_factory=dict)
    # Configured channels missing on the stick at the last check.
    untaught_channels: frozenset[int] = frozenset()
    # The configuration the entities were set up with (see
    # _async_update_listener).
    config: tuple[Any, ...] = ()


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
    """Register the actions and import a legacy YAML configuration."""
    # Registered here, not per entry, so the action exists (and gives a clear
    # error) even while no transmitter is loaded.
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        SERVICE_TILT_STEP,
        entity_domain=COVER_DOMAIN,
        schema=TILT_STEP_SCHEMA,
        func="async_tilt_step",
    )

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


def _async_get_or_create_hub(
    hass: HomeAssistant, entry: EleroConfigEntry
) -> dr.DeviceEntry:
    """Return the transmitter device the covers, groups and lights connect via."""
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.data[CONF_TRANSMITTER_SERIAL_NUMBER])},
        manufacturer=MANUFACTURER,
        model=TRANSMITTER_MODEL,
        name=transmitter_device_name(hass, entry),
        serial_number=entry.data[CONF_TRANSMITTER_SERIAL_NUMBER],
    )


def transmitter_device_name(hass: HomeAssistant, entry: EleroConfigEntry) -> str:
    """Return the name of a transmitter device.

    Home Assistant shows every entity name after its device name, so the name
    is kept short: "Elero" for the first transmitter, "Elero <serial number>"
    for any further one.
    """
    entries = sorted(
        hass.config_entries.async_entries(DOMAIN),
        key=lambda other: (other.created_at, other.entry_id),
    )
    if not entries or entries[0].entry_id == entry.entry_id:
        return DEVICE_NAME
    return f"{DEVICE_NAME} {entry.data[CONF_TRANSMITTER_SERIAL_NUMBER]}"


async def async_migrate_entry(hass: HomeAssistant, entry: EleroConfigEntry) -> bool:
    """Migrate an entry to version 3 (covers, groups and lights as subentries).

    Version 1 stored covers and groups as subentries, all on the transmitter
    device. Version 2 moved them to the entry options, as a device belongs to
    a single subentry. Since 4.1.0 every cover, group and light has a device
    of its own, so version 3 stores each as a subentry again: its device
    links to the subentry, and the device page offers its settings.
    """
    if entry.version > 3:
        return False
    if entry.version == 1:
        _async_migrate_v1(hass, entry)
    if entry.version == 2:
        _async_migrate_v2(hass, entry)
    if entry.minor_version < 2:
        # 4.11.0: the polling interval is no longer configurable (HA quality
        # scale rule "appropriate-polling"); a stored value is dropped.
        options = dict(entry.options)
        options.pop(CONF_SCAN_INTERVAL, None)
        hass.config_entries.async_update_entry(entry, options=options, minor_version=2)
    if entry.minor_version < 3:
        # 4.14.0: the move of 4.0.0 entities to their own device ran at every
        # start until now; it runs once here.
        _async_move_to_cover_devices(hass, entry)
        hass.config_entries.async_update_entry(entry, minor_version=3)
    return True


@callback
def _async_migrate_v1(hass: HomeAssistant, entry: EleroConfigEntry) -> None:
    """Move the version 1 cover and group subentries to the options."""
    # Deferred import: the config flow imports this package.
    from .config_flow import cover_option, entry_options, group_option  # noqa: PLC0415

    serial_number = entry.data[CONF_TRANSMITTER_SERIAL_NUMBER]
    covers = list(entry.options.get(CONF_COVERS, []))
    groups = list(entry.options.get(CONF_GROUPS, []))
    configured = {cover[CONF_CHANNEL] for cover in covers}
    unique_ids: dict[str, str] = {}
    for sub in entry.subentries.values():
        if sub.subentry_type == SUBENTRY_COVER:
            channel = sub.data[CONF_CHANNEL]
            unique_ids[sub.subentry_id] = f"{serial_number}_{channel}"
            if channel not in configured:
                configured.add(channel)
                covers.append(
                    cover_option(
                        sub.title,
                        channel,
                        sub.data.get(CONF_DEVICE_CLASS, DEFAULT_ELERO_DEVICE_CLASS),
                        sub.data[CONF_SUPPORTED_FEATURES],
                    )
                )
        elif sub.subentry_type == SUBENTRY_GROUP:
            # The subentry ID is part of the unique ID, so it stays the group ID.
            unique_ids[sub.subentry_id] = f"{serial_number}_group_{sub.subentry_id}"
            groups.append(
                group_option(
                    sub.title,
                    sub.data[CONF_CHANNELS],
                    sub.data[CONF_SUPPORTED_FEATURES],
                    group_id=sub.subentry_id,
                )
            )

    hub = _async_get_or_create_hub(hass, entry)
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(entity_registry, entry.entry_id):
        if entity.config_subentry_id is None:
            continue
        # The name and area of the cover's own device move to the entity.
        changes: dict[str, Any] = {"config_subentry_id": None, "device_id": hub.id}
        device = (
            device_registry.async_get(entity.device_id) if entity.device_id else None
        )
        if device is not None and device.id != hub.id:
            if entity.name is None and device.name_by_user:
                changes["name"] = device.name_by_user
            if entity.area_id is None and device.area_id:
                changes["area_id"] = device.area_id
        entity_registry.async_update_entity(entity.entity_id, **changes)

    hass.config_entries.async_update_entry(
        entry, options=entry_options(covers, groups), version=2
    )
    # Removing the subentries removes their devices. Their entities were
    # moved to the transmitter first, so they are kept.
    for subentry_id in list(entry.subentries):
        hass.config_entries.async_remove_subentry(entry, subentry_id)
    _LOGGER.info(
        "Migrated Elero transmitter %s: %d covers and %d groups moved to the options",
        serial_number,
        len(covers),
        len(groups),
    )


@callback
def _async_migrate_v2(hass: HomeAssistant, entry: EleroConfigEntry) -> None:
    """Move the covers, groups and lights from the options to subentries.

    Devices and entities move to their subentry; unique IDs, entity IDs,
    names and areas are kept.
    """
    # Deferred import: the config flow imports this package.
    from .config_flow import cover_subentry, group_subentry, light_subentry  # noqa: PLC0415

    serial_number = entry.data[CONF_TRANSMITTER_SERIAL_NUMBER]
    options = dict(entry.options)
    covers = options.pop(CONF_COVERS, [])
    groups = options.pop(CONF_GROUPS, [])
    lights = options.pop(CONF_LIGHTS, [])

    # (subentry, unique ID of its device, its entities as (domain, unique ID))
    receivers: list[tuple[Any, str, list[tuple[str, str]]]] = []
    for cover in covers:
        unique_id = cover_unique_id(serial_number, cover[CONF_CHANNEL])
        receivers.append(
            (
                cover_subentry(cover),
                unique_id,
                [
                    (COVER_DOMAIN, unique_id),
                    (
                        Platform.SENSOR,
                        f"{serial_number}_{cover[CONF_CHANNEL]}_elero_state",
                    ),
                    *(
                        (
                            Platform.BUTTON,
                            button_unique_id(serial_number, cover[CONF_CHANNEL], key),
                        )
                        for key in POSITION_BUTTON_KEYS
                    ),
                ],
            )
        )
    for group in groups:
        unique_id = group_unique_id(serial_number, group[CONF_GROUP_ID])
        receivers.append(
            (group_subentry(group), unique_id, [(COVER_DOMAIN, unique_id)])
        )
    for light in lights:
        unique_id = light_unique_id(serial_number, light[CONF_CHANNEL])
        receivers.append(
            (light_subentry(light), unique_id, [(Platform.LIGHT, unique_id)])
        )

    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    used: set[str] = set()
    for data, device_unique_id, entities in receivers:
        if data["unique_id"] is not None and data["unique_id"] in used:
            _LOGGER.warning(
                "Elero transmitter %s: '%s' uses a channel twice, it is dropped",
                serial_number,
                data["title"],
            )
            continue
        used.add(data["unique_id"])
        subentry = ConfigSubentry(**data)
        hass.config_entries.async_add_subentry(entry, subentry)
        device = _async_get_entry_device(
            device_registry, entry.entry_id, device_unique_id
        )
        if device is not None:
            async_move_device_to_subentry(
                device_registry, device, entry.entry_id, subentry.subentry_id
            )
        for domain, unique_id in entities:
            entity_id = entity_registry.async_get_entity_id(domain, DOMAIN, unique_id)
            if entity_id is not None:
                entity_registry.async_update_entity(
                    entity_id, config_subentry_id=subentry.subentry_id
                )

    hass.config_entries.async_update_entry(entry, options=options, version=3)
    _LOGGER.info(
        "Migrated Elero transmitter %s: %d covers, %d groups and %d lights "
        "moved to subentries",
        serial_number,
        len(covers),
        len(groups),
        len(lights),
    )


@callback
def _async_get_entry_device(
    device_registry: dr.DeviceRegistry, entry_id: str, unique_id: str
) -> dr.DeviceEntry | None:
    """Return the device of the entry with the identifier (DOMAIN, unique_id).

    async_get_device is deprecated since Home Assistant 2026.8; older versions
    lack async_get_device_by_identifier.
    """
    get_by_identifier = getattr(device_registry, "async_get_device_by_identifier", None)
    if get_by_identifier is not None:
        return get_by_identifier((DOMAIN, unique_id), entry_id)
    return device_registry.async_get_device(identifiers={(DOMAIN, unique_id)})


@callback
def async_move_device_to_subentry(
    device_registry: dr.DeviceRegistry,
    device: dr.DeviceEntry,
    entry_id: str,
    subentry_id: str,
) -> None:
    """Move a device of the entry to one of its subentries.

    Home Assistant 2026.8 added new_config_subentry_id for this. Older
    versions add the device to the subentry and then remove it from the
    entry without subentry (deprecated since 2026.8, works until 2027.8).
    """
    try:
        device_registry.async_update_device(
            device.id, new_config_subentry_id=subentry_id
        )
    except TypeError:
        device_registry.async_update_device(
            device.id,
            add_config_entry_id=entry_id,
            add_config_subentry_id=subentry_id,
        )
        device_registry.async_update_device(
            device.id,
            remove_config_entry_id=entry_id,
            remove_config_subentry_id=None,
        )


async def async_setup_entry(hass: HomeAssistant, entry: EleroConfigEntry) -> bool:
    """Set up an Elero transmitter from a config entry."""
    _async_prune_groups(hass, entry)
    try:
        transmitter = await hass.async_add_executor_job(_connect, dict(entry.data))
    except EleroError as err:
        raise ConfigEntryNotReady(str(err)) from err

    _async_get_or_create_hub(hass, entry)
    _async_remove_stale_entities(hass, entry)
    _async_move_to_cover_devices(hass, entry, yaml_only=True)
    coordinator = EleroCoordinator(
        hass, entry, transmitter, list(_configured_channels(entry))
    )
    entry.runtime_data = EleroRuntimeData(
        transmitter=transmitter, coordinator=coordinator, config=_config(entry)
    )

    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        await hass.async_add_executor_job(transmitter.close_serial)
        raise
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    # The first poll runs after the setup, not in async_config_entry_first_
    # refresh: asking every receiver of a slow stick would delay the setup.
    # Until a receiver answers, its state is unknown.
    entry.async_create_task(
        hass, coordinator.async_refresh(), name=f"{coordinator.name} first poll"
    )
    async_update_untaught_channels(hass, entry)
    _async_start_channel_check(hass, entry)
    _async_warn_elero_state_attribute(hass, entry)
    return True


ELERO_STATE_ATTRIBUTE_ISSUE = "deprecated_elero_state_attribute"


@callback
def _async_warn_elero_state_attribute(
    hass: HomeAssistant, entry: EleroConfigEntry
) -> None:
    """Tell once that the elero_state attribute of covers goes in 5.0.0.

    The Elero state sensor of each cover shows the same value. Home
    Assistant keeps the notice dismissed once the user ignores it.
    """
    if not entry_covers(entry):
        return
    if not hass.data.get(ELERO_STATE_ATTRIBUTE_ISSUE):
        hass.data[ELERO_STATE_ATTRIBUTE_ISSUE] = True
        _LOGGER.info(
            "The elero_state attribute of Elero covers is deprecated and will be"
            " removed in 5.0.0; use the Elero state sensor of the cover instead"
        )
    ir.async_create_issue(
        hass,
        DOMAIN,
        ELERO_STATE_ATTRIBUTE_ISSUE,
        is_fixable=False,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ELERO_STATE_ATTRIBUTE_ISSUE,
        learn_more_url="https://github.com/W00D00/home-assistant-elero#elero-state-sensor",
    )


@callback
def _async_prune_groups(hass: HomeAssistant, entry: EleroConfigEntry) -> None:
    """Drop removed covers from the groups.

    A group with fewer than two covers left is removed.
    """
    channels = {cover[CONF_CHANNEL] for cover in entry_covers(entry)}
    for subentry in list(entry.subentries.values()):
        if subentry.subentry_type != SUBENTRY_GROUP:
            continue
        members = list(subentry.data[CONF_CHANNELS])
        kept = [channel for channel in members if channel in channels]
        if kept == members:
            continue
        if len(kept) < 2:
            _LOGGER.info("Removing Elero group '%s': too few covers", subentry.title)
            hass.config_entries.async_remove_subentry(entry, subentry.subentry_id)
        else:
            hass.config_entries.async_update_subentry(
                entry, subentry, data={**subentry.data, CONF_CHANNELS: kept}
            )


def untaught_issue_id(entry: EleroConfigEntry) -> str:
    """Return the ID of the repair issue about untaught channels."""
    return f"{ISSUE_CHANNELS_NOT_TAUGHT}_{entry.entry_id}"


def _configured_channels(entry: EleroConfigEntry) -> dict[int, str]:
    """Return the names of the configured covers and lights by channel."""
    channels = {cover[CONF_CHANNEL]: cover[CONF_NAME] for cover in entry_covers(entry)}
    channels.update(
        {light[CONF_CHANNEL]: light[CONF_NAME] for light in entry_lights(entry)}
    )
    return channels


@callback
def async_update_untaught_channels(
    hass: HomeAssistant, entry: EleroConfigEntry
) -> None:
    """Raise or clear the repair issue about channels missing on the stick.

    A configured cover or light whose channel is not taught to the stick
    never answers: it stays unavailable and is not polled (a query would
    only block the serial line until it times out). The comparison uses the
    channels read at the last "Easy Check".
    """
    runtime = entry.runtime_data
    serial_number = entry.data[CONF_TRANSMITTER_SERIAL_NUMBER]
    learned = runtime.transmitter.learned_channels
    configured = _configured_channels(entry)
    missing = frozenset(channel for channel in configured if channel not in learned)
    previous = runtime.untaught_channels
    runtime.untaught_channels = missing

    if missing != previous:
        for channel in sorted(missing - previous):
            _LOGGER.warning(
                "The channel %s of '%s' is not taught to the transmitter '%s', "
                "it is not polled until it is taught again",
                channel,
                configured[channel],
                serial_number,
            )
        for channel in sorted(previous - missing):
            if channel in configured:
                _LOGGER.info(
                    "The channel %s of '%s' is taught to the transmitter '%s' again",
                    channel,
                    configured[channel],
                    serial_number,
                )

    if not missing:
        ir.async_delete_issue(hass, DOMAIN, untaught_issue_id(entry))
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        untaught_issue_id(entry),
        is_fixable=False,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_CHANNELS_NOT_TAUGHT,
        translation_placeholders={
            "transmitter": serial_number,
            "channels": "\n".join(
                f"- {configured[channel]}: {channel}" for channel in sorted(missing)
            ),
        },
    )


@callback
def _async_start_channel_check(hass: HomeAssistant, entry: EleroConfigEntry) -> None:
    """Read the taught channels of the stick again from time to time."""
    transmitter = entry.runtime_data.transmitter
    running = False

    async def _async_check(_now: datetime) -> None:
        nonlocal running
        if running:
            return
        running = True
        try:
            await hass.async_add_executor_job(transmitter.check, PRIORITY_INFO)
        except EleroError as err:
            # Keep the last known channels; the polls report the stick's state.
            _LOGGER.debug("Could not read the taught channels: %s", err)
        else:
            async_update_untaught_channels(hass, entry)
        finally:
            running = False

    entry.async_on_unload(
        async_track_time_interval(
            hass,
            _async_check,
            CHANNEL_CHECK_INTERVAL,
            name=f"Elero transmitter {entry.title} channel check",
            cancel_on_shutdown=True,
        )
    )


def _configured_receivers(
    entry: EleroConfigEntry,
) -> dict[str, tuple[str, str, str]]:
    """Return name, model and subentry ID of each cover, group and light.

    Keyed by the unique ID of the main entity, which is also the device
    identifier.
    """
    serial_number = entry.data[CONF_TRANSMITTER_SERIAL_NUMBER]
    receivers = {
        cover_unique_id(serial_number, cover[CONF_CHANNEL]): (
            cover[CONF_NAME],
            cover.get(CONF_DEVICE_CLASS, DEFAULT_ELERO_DEVICE_CLASS).capitalize(),
            cover[CONF_SUBENTRY_ID],
        )
        for cover in entry_covers(entry)
    }
    receivers.update(
        {
            group_unique_id(serial_number, group[CONF_GROUP_ID]): (
                group[CONF_NAME],
                "Elero group",
                group[CONF_SUBENTRY_ID],
            )
            for group in entry_groups(entry)
        }
    )
    receivers.update(
        {
            light_unique_id(serial_number, light[CONF_CHANNEL]): (
                light[CONF_NAME],
                light_model(light.get(CONF_DIMMABLE, False)),
                light[CONF_SUBENTRY_ID],
            )
            for light in entry_lights(entry)
        }
    )
    return receivers


def _async_remove_stale_entities(hass: HomeAssistant, entry: EleroConfigEntry) -> None:
    """Remove the entities and devices of covers and groups no longer configured."""
    serial_number = entry.data[CONF_TRANSMITTER_SERIAL_NUMBER]
    receivers = _configured_receivers(entry)
    channels = [cover[CONF_CHANNEL] for cover in entry_covers(entry)]
    configured = (
        set(receivers)
        | {f"{serial_number}_{channel}_elero_state" for channel in channels}
        | {
            button_unique_id(serial_number, channel, key)
            for channel in channels
            for key in POSITION_BUTTON_KEYS
        }
    )
    entity_registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(entity_registry, entry.entry_id):
        if entity.unique_id not in configured:
            _LOGGER.debug("Removing stale Elero entity %s", entity.entity_id)
            entity_registry.async_remove(entity.entity_id)
    device_registry = dr.async_get(hass)
    known = {(DOMAIN, serial_number)} | {(DOMAIN, uid) for uid in receivers}
    for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
        if not device.identifiers & known:
            _LOGGER.debug("Removing stale Elero device %s", device.name)
            device_registry.async_remove_device(device.id)


def _async_create_receiver_devices(
    hass: HomeAssistant, entry: EleroConfigEntry, hub: dr.DeviceEntry
) -> None:
    """Create the devices of covers and groups, connected via the transmitter."""
    device_registry = dr.async_get(hass)
    for unique_id, (name, model, subentry_id) in _configured_receivers(entry).items():
        device = device_registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            config_subentry_id=subentry_id,
            **receiver_device_info(unique_id, name, model),
        )
        if device.via_device_id != hub.id:
            device_registry.async_update_device(device.id, via_device_id=hub.id)


@callback
def _async_move_to_cover_devices(
    hass: HomeAssistant, entry: EleroConfigEntry, *, yaml_only: bool = False
) -> None:
    """Move the cover entities of 4.0.0 from the transmitter to their own device.

    The config entry migration moves every such entity once. At setup only
    the YAML entities of 3.x taken over by an imported entry are moved
    (yaml_only): they belong to no config entry yet.

    In 4.0.0 all entities belonged to the transmitter device, so Home
    Assistant showed "Elero" before every name. Since 4.1.0 each cover and
    group has its own device. A name or area the user gave such an entity
    moves to the new device, so the entity shows the device name and every
    entity of the cover is in that area.
    """
    hub = _async_get_or_create_hub(hass, entry)
    _async_create_receiver_devices(hass, entry, hub)
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    for unique_id, (name, _model, _subentry_id) in _configured_receivers(entry).items():
        entity_id = entity_registry.async_get_entity_id(COVER_DOMAIN, DOMAIN, unique_id)
        entity = entity_registry.async_get(entity_id) if entity_id else None
        if entity is None or entity.device_id not in (None, hub.id):
            continue
        if yaml_only and entity.config_entry_id is not None:
            continue
        device = _async_get_entry_device(device_registry, entry.entry_id, unique_id)
        if device is None:
            continue
        device_changes: dict[str, Any] = {}
        entity_changes: dict[str, Any] = {"device_id": device.id}
        if entity.name is not None:
            if entity.name != name:
                device_changes["name_by_user"] = entity.name
            entity_changes["name"] = None
        if entity.area_id is not None:
            device_changes["area_id"] = entity.area_id
            entity_changes["area_id"] = None
        entity_registry.async_update_entity(entity.entity_id, **entity_changes)
        if device_changes:
            device_registry.async_update_device(device.id, **device_changes)
        _LOGGER.debug("Moved Elero entity %s to its own device", entity.entity_id)


# Cover settings the covers change themselves while running.
LEARNED_KEYS = frozenset(
    {
        CONF_TRAVEL_TIME_UP,
        CONF_TRAVEL_TIME_DOWN,
        CONF_TRAVEL_SAMPLES_UP,
        CONF_TRAVEL_SAMPLES_DOWN,
    }
)
LEARNED_TIMES = (CONF_TRAVEL_TIME_UP, CONF_TRAVEL_TIME_DOWN)


def _config(entry: EleroConfigEntry) -> tuple[Any, ...]:
    """Return the configuration of an entry, to compare it after a change."""
    return (
        dict(entry.data),
        dict(entry.options),
        {
            subentry_id: (sub.subentry_type, sub.title, dict(sub.data))
            for subentry_id, sub in entry.subentries.items()
        },
    )


def _only_learned(old: tuple[Any, ...], new: tuple[Any, ...]) -> bool:
    """Return True if only learned travel times changed, which need no reload.

    A cover takes over a learned travel time itself; only one that had no
    travel time yet needs a reload, as it gets position control.
    """
    if not old or old[:2] != new[:2] or old[2].keys() != new[2].keys():
        return False
    for subentry_id, (subentry_type, title, data) in new[2].items():
        old_type, old_title, old_data = old[2][subentry_id]
        if (subentry_type, title) != (old_type, old_title):
            return False
        changed = {
            key
            for key in old_data.keys() | data.keys()
            if old_data.get(key) != data.get(key)
        }
        if not changed <= LEARNED_KEYS:
            return False
        if any(key in changed and not old_data.get(key) for key in LEARNED_TIMES):
            return False
    return True


async def _async_update_listener(hass: HomeAssistant, entry: EleroConfigEntry) -> None:
    """Reload the entry when a cover, group or light (subentry) changes.

    Not when a cover only learned its travel times (see learning.py).
    """
    runtime = entry.runtime_data
    config = _config(entry)
    if _only_learned(runtime.config, config):
        runtime.config = config
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: EleroConfigEntry) -> bool:
    """Unload an Elero config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await hass.async_add_executor_job(entry.runtime_data.transmitter.close_serial)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: EleroConfigEntry) -> None:
    """Remove the repair issue of a deleted transmitter."""
    ir.async_delete_issue(hass, DOMAIN, untaught_issue_id(entry))


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: EleroConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow removing devices that are no longer configured.

    The transmitter is removed with its entry, covers and groups in the
    options of the transmitter.
    """
    known = {(DOMAIN, entry.unique_id)} | {
        (DOMAIN, unique_id) for unique_id in _configured_receivers(entry)
    }
    return not device_entry.identifiers & known
