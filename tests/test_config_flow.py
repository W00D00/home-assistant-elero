"""Tests for the Elero config flow and subentry flows."""

from __future__ import annotations

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    SOURCE_USB,
    SOURCE_USER,
    ConfigEntryState,
    ConfigSubentryData,
)
from homeassistant.const import CONF_DEVICE_CLASS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.usb import UsbServiceInfo

from custom_components.elero.const import (
    CONF_CHANNEL,
    CONF_CHANNELS,
    CONF_CONNECTION,
    CONF_DEVICE_PATH,
    CONF_REMOTE_TRANSMITTERS_ADDRESS,
    CONF_SUPPORTED_FEATURES,
    CONF_TRANSMITTER_SERIAL_NUMBER,
    CONNECTION_REMOTE,
    CONNECTION_SERIAL,
    DOMAIN,
    SUBENTRY_COVER,
    SUBENTRY_GROUP,
)

from .conftest import DEVICE_PATH, SERIAL_NUMBER, FakePort, FakeStick


async def _start_user_flow(hass: HomeAssistant, step: str) -> str:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": step}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == step
    return result["flow_id"]


async def test_serial_flow_creates_covers_for_taught_channels(
    hass: HomeAssistant, stick: FakeStick
) -> None:
    stick.learned = {1, 3, 9}
    flow_id = await _start_user_flow(hass, CONNECTION_SERIAL)

    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_DEVICE_PATH: DEVICE_PATH, "add_channels": True}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == f"Elero Transmitter {SERIAL_NUMBER}"
    assert result["result"].unique_id == SERIAL_NUMBER
    assert result["data"][CONF_CONNECTION] == CONNECTION_SERIAL
    assert result["data"][CONF_DEVICE_PATH] == DEVICE_PATH
    assert result["data"][CONF_TRANSMITTER_SERIAL_NUMBER] == SERIAL_NUMBER

    entry = result["result"]
    channels = sorted(sub.data[CONF_CHANNEL] for sub in entry.subentries.values())
    assert channels == [1, 3, 9]
    assert hass.states.get("cover.channel_3") is not None


async def test_serial_flow_without_covers(hass: HomeAssistant) -> None:
    flow_id = await _start_user_flow(hass, CONNECTION_SERIAL)
    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_DEVICE_PATH: DEVICE_PATH, "add_channels": False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].subentries == {}


async def test_serial_flow_unknown_port_needs_serial_number(
    hass: HomeAssistant, ports: list[FakePort]
) -> None:
    ports.append(FakePort("/dev/ttyACM0", None, None, None))
    flow_id = await _start_user_flow(hass, CONNECTION_SERIAL)

    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_DEVICE_PATH: "/dev/ttyACM0", "add_channels": False}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {
        CONF_TRANSMITTER_SERIAL_NUMBER: "serial_number_required"
    }

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_DEVICE_PATH: "/dev/ttyACM0",
            CONF_TRANSMITTER_SERIAL_NUMBER: " B1234567 ",
            "add_channels": False,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_TRANSMITTER_SERIAL_NUMBER] == "B1234567"


async def test_serial_flow_cannot_connect(
    hass: HomeAssistant, stick: FakeStick
) -> None:
    flow_id = await _start_user_flow(hass, CONNECTION_SERIAL)
    stick.fail_open = True

    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_DEVICE_PATH: DEVICE_PATH, "add_channels": True}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == CONNECTION_SERIAL
    assert result["errors"] == {"base": "cannot_connect"}

    stick.fail_open = False
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DEVICE_PATH: DEVICE_PATH, "add_channels": False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_serial_flow_already_configured(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    flow_id = await _start_user_flow(hass, CONNECTION_SERIAL)
    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_DEVICE_PATH: DEVICE_PATH, "add_channels": True}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_remote_flow(hass: HomeAssistant, stick: FakeStick) -> None:
    flow_id = await _start_user_flow(hass, CONNECTION_REMOTE)

    stick.fail_open = True
    result = await hass.config_entries.flow.async_configure(
        flow_id,
        {
            CONF_REMOTE_TRANSMITTERS_ADDRESS: "10.0.0.2:2000",
            CONF_TRANSMITTER_SERIAL_NUMBER: "REMOTE1",
            "add_channels": False,
        },
    )
    assert result["errors"] == {"base": "cannot_connect"}
    assert result["step_id"] == CONNECTION_REMOTE

    stick.fail_open = False
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_REMOTE_TRANSMITTERS_ADDRESS: " 10.0.0.2:2000 ",
            CONF_TRANSMITTER_SERIAL_NUMBER: "REMOTE1",
            "add_channels": False,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_CONNECTION: CONNECTION_REMOTE,
        CONF_REMOTE_TRANSMITTERS_ADDRESS: "10.0.0.2:2000",
        CONF_TRANSMITTER_SERIAL_NUMBER: "REMOTE1",
    }


def _usb_info(serial_number: str | None = SERIAL_NUMBER) -> UsbServiceInfo:
    return UsbServiceInfo(
        device=DEVICE_PATH,
        vid="0403",
        pid="6001",
        serial_number=serial_number,
        manufacturer="elero GmbH",
        description="Transmitter Stick",
    )


async def test_usb_discovery(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USB}, data=_usb_info()
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "usb_confirm"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"add_channels": False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_DEVICE_PATH] == DEVICE_PATH


async def test_usb_discovery_cannot_connect(
    hass: HomeAssistant, stick: FakeStick
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USB}, data=_usb_info()
    )
    stick.fail_open = True
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"add_channels": False}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "usb_confirm"
    assert result["errors"] == {"base": "cannot_connect"}


async def test_usb_discovery_without_serial(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USB}, data=_usb_info(None)
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_serial_number"


async def test_usb_discovery_keeps_path(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    info = _usb_info()
    info.device = "/dev/ttyUSB3"
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USB}, data=info
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    # The stable by-id path is not replaced by the kernel name.
    assert config_entry.data[CONF_DEVICE_PATH] == DEVICE_PATH


async def test_reconfigure(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    stick: FakeStick,
    ports: list[FakePort],
) -> None:
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_RECONFIGURE, "entry_id": config_entry.entry_id},
    )
    assert result["step_id"] == "reconfigure"

    stick.bad_ports.add("/dev/ttyUSB9")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DEVICE_PATH: "/dev/ttyUSB9"}
    )
    assert result["errors"] == {"base": "cannot_connect"}
    # The entry was unloaded for the test and is running again.
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED

    ports.append(FakePort("/dev/ttyUSB2", "OTHER", "elero GmbH", "Transmitter Stick"))
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DEVICE_PATH: "/dev/ttyUSB2"}
    )
    assert result["errors"] == {"base": "wrong_stick"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DEVICE_PATH: "/dev/ttyUSB1"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert config_entry.data[CONF_DEVICE_PATH] == "/dev/ttyUSB1"
    assert config_entry.state is ConfigEntryState.LOADED
    assert config_entry.runtime_data.transmitter.connected


async def test_reconfigure_remote(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="REMOTE1",
        data={
            CONF_CONNECTION: CONNECTION_REMOTE,
            CONF_REMOTE_TRANSMITTERS_ADDRESS: "10.0.0.2:2000",
            CONF_TRANSMITTER_SERIAL_NUMBER: "REMOTE1",
        },
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_REMOTE_TRANSMITTERS_ADDRESS: "10.0.0.3:2000"}
    )
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_REMOTE_TRANSMITTERS_ADDRESS] == "10.0.0.3:2000"


async def test_add_cover_subentry(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.learned = {1, 2, 5}
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.subentries.async_init(
        (config_entry.entry_id, SUBENTRY_COVER), context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    # Only taught channels which are not configured yet are offered.
    channel_selector = result["data_schema"].schema[CONF_CHANNEL]
    assert channel_selector.config["options"] == ["5"]

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            CONF_NAME: "Bathroom",
            CONF_CHANNEL: "5",
            CONF_DEVICE_CLASS: "roller_shutter",
            CONF_SUPPORTED_FEATURES: ["up", "down"],
        },
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY

    subentry = next(
        sub for sub in config_entry.subentries.values() if sub.title == "Bathroom"
    )
    assert subentry.unique_id == "channel_5"
    assert subentry.data == {
        CONF_CHANNEL: 5,
        CONF_DEVICE_CLASS: "roller shutter",
        CONF_SUPPORTED_FEATURES: ["up", "down"],
    }
    # The entry was reloaded and the new cover exists.
    assert hass.states.get("cover.bathroom") is not None


async def test_add_cover_subentry_no_free_channel(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.learned = {1, 2}
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.subentries.async_init(
        (config_entry.entry_id, SUBENTRY_COVER), context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_free_channels"


async def test_add_cover_subentry_entry_not_loaded(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """Without a connection all channels except the configured ones are offered."""
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.subentries.async_init(
        (config_entry.entry_id, SUBENTRY_COVER), context={"source": SOURCE_USER}
    )
    options = result["data_schema"].schema[CONF_CHANNEL].config["options"]
    assert options == [str(ch) for ch in range(3, 16)]


async def test_reconfigure_cover_subentry(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    subentry = next(iter(config_entry.subentries.values()))

    result = await config_entry.start_subentry_reconfigure_flow(
        hass, subentry.subentry_id
    )
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            CONF_NAME: "Terrace door",
            CONF_DEVICE_CLASS: "rolling_door",
            CONF_SUPPORTED_FEATURES: ["up", "down", "stop"],
        },
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"

    subentry = config_entry.subentries[subentry.subentry_id]
    assert subentry.title == "Terrace door"
    assert subentry.data[CONF_CHANNEL] == 1
    assert subentry.data[CONF_DEVICE_CLASS] == "rolling door"


async def test_add_group_subentry(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.subentries.async_init(
        (config_entry.entry_id, SUBENTRY_GROUP), context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    options = result["data_schema"].schema[CONF_CHANNELS].config["options"]
    assert [o["label"] for o in options] == ["1: Living room", "2: Kitchen"]

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {CONF_NAME: "Ground floor", CONF_CHANNELS: ["1"], CONF_SUPPORTED_FEATURES: []},
    )
    assert result["errors"] == {CONF_CHANNELS: "select_two_channels"}

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            CONF_NAME: "Ground floor",
            CONF_CHANNELS: ["2", "1"],
            CONF_SUPPORTED_FEATURES: ["up", "down", "stop"],
        },
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    group = next(
        sub
        for sub in config_entry.subentries.values()
        if sub.subentry_type == SUBENTRY_GROUP
    )
    assert group.data[CONF_CHANNELS] == [1, 2]
    assert hass.states.get("cover.ground_floor") is not None


async def test_add_group_needs_two_covers(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=SERIAL_NUMBER, data={})
    entry.add_to_hass(hass)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_GROUP), context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_enough_covers"


async def test_reconfigure_group_subentry(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=SERIAL_NUMBER,
        data=dict(config_entry.data),
        subentries_data=[
            *(
                ConfigSubentryData(
                    data=dict(sub.data),
                    subentry_type=sub.subentry_type,
                    title=sub.title,
                    unique_id=sub.unique_id,
                )
                for sub in config_entry.subentries.values()
            ),
            ConfigSubentryData(
                data={CONF_CHANNELS: [1, 2], CONF_SUPPORTED_FEATURES: ["up"]},
                subentry_type=SUBENTRY_GROUP,
                title="Group",
                unique_id=None,
            ),
        ],
    )
    entry.add_to_hass(hass)
    group = next(
        sub for sub in entry.subentries.values() if sub.subentry_type == SUBENTRY_GROUP
    )
    result = await entry.start_subentry_reconfigure_flow(hass, group.subentry_id)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {CONF_NAME: "Group", CONF_CHANNELS: ["2"], CONF_SUPPORTED_FEATURES: ["up"]},
    )
    assert result["errors"] == {CONF_CHANNELS: "select_two_channels"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            CONF_NAME: "All",
            CONF_CHANNELS: ["1", "2"],
            CONF_SUPPORTED_FEATURES: ["up", "down"],
        },
    )
    assert result["reason"] == "reconfigure_successful"
    group = entry.subentries[group.subentry_id]
    assert group.title == "All"
    assert group.data[CONF_SUPPORTED_FEATURES] == ["up", "down"]
