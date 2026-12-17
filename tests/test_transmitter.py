"""Tests for the Elero transmitter protocol."""

from __future__ import annotations

import logging
import time
from typing import Any

import pytest

from custom_components.elero.transmitter import (
    INFO_BOTTOM_POSITION_STOP,
    INFO_MOVING_DOWN,
    INFO_TOP_POSITION_STOP,
    PAYLOAD_DOWN,
    PAYLOAD_UP,
    EleroError,
    EleroQueryDeferred,
    EleroRemoteTransmitter,
    EleroTransmitter,
    bytes_to_channels,
    calculate_checksum,
    channels_to_bytes,
    discover_sticks,
    list_serial_ports,
)

from .conftest import DEVICE_PATH, SERIAL_NUMBER, STATUS_BOTTOM, FakePort, FakeStick


@pytest.mark.parametrize(
    ("channels", "expected"),
    [
        ([1], (0x00, 0x01)),
        ([8], (0x00, 0x80)),
        ([9], (0x01, 0x00)),
        ([15], (0x40, 0x00)),
        ([1, 2, 9], (0x01, 0x03)),
        (range(1, 16), (0x7F, 0xFF)),
    ],
)
def test_channel_mask(channels: Any, expected: tuple[int, int]) -> None:
    assert channels_to_bytes(channels) == expected
    assert bytes_to_channels(*expected) == set(channels)


@pytest.mark.parametrize("channel", [0, 16, -1])
def test_invalid_channel(channel: int) -> None:
    with pytest.raises(ValueError):
        channels_to_bytes([channel])


def test_checksum() -> None:
    frame = [0xAA, 0x05, 0x4C, 0x00, 0x01, 0x20]
    assert (sum(frame) + calculate_checksum(*frame)) % 256 == 0


def test_connect_reads_learned_channels(stick: FakeStick) -> None:
    stick.learned = {1, 2, 9}
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    assert transmitter.connected
    assert transmitter.learned_channels == {1, 2, 9}
    assert transmitter.serial_number == SERIAL_NUMBER


def test_connect_fails(stick: FakeStick) -> None:
    stick.fail_open = True
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    with pytest.raises(EleroError):
        transmitter.connect()
    assert not transmitter.connected


def test_single_channel_commands(stick: FakeStick) -> None:
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    responses: list[dict[str, Any]] = []
    assert transmitter.register_channel(3, responses.append)

    transmitter.down(3)
    assert stick.sent == [((3,), PAYLOAD_DOWN)]
    assert responses[-1]["status"] == INFO_MOVING_DOWN
    assert responses[-1]["chs"] == {3}

    stick.status[3] = STATUS_BOTTOM
    transmitter.info(3)
    assert responses[-1]["status"] == INFO_BOTTOM_POSITION_STOP


def test_group_command_uses_one_telegram(stick: FakeStick) -> None:
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    calls: dict[int, list[str]] = {1: [], 2: [], 9: []}
    for channel, received in calls.items():
        transmitter.register_channel(
            channel, lambda resp, received=received: received.append(resp["status"])
        )
    stick.commands.clear()

    transmitter.send([9, 2, 1, 2], PAYLOAD_UP)

    assert len(stick.commands) == 1
    assert stick.commands[0][3:5] == bytes([0x01, 0x03])
    assert stick.sent == [((1, 2, 9), PAYLOAD_UP)]
    # The response addresses all channels, every callback is called.
    assert all(received for received in calls.values())


def test_unconfirmed_group_command_is_sent_once(stick: FakeStick) -> None:
    stick.confirm_groups = False
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    received: list[Any] = []
    transmitter.register_channel(1, received.append)
    stick.commands.clear()

    transmitter.send([1, 2], PAYLOAD_UP)

    # No retry (it would repeat the radio command) and no error.
    assert len(stick.commands) == 1
    assert stick.sent == [((1, 2), PAYLOAD_UP)]
    assert received == []


def test_unconfirmed_single_command_still_fails(stick: FakeStick) -> None:
    stick.confirm_groups = False
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    stick.silent = True
    with pytest.raises(EleroError):
        transmitter.send([1], PAYLOAD_UP)


def test_unregistered_channel_is_ignored(stick: FakeStick) -> None:
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    received: list[Any] = []
    transmitter.register_channel(1, received.append)
    transmitter.unregister_channel(1)
    transmitter.up(1)
    assert received == []


def test_register_unlearned_channel(stick: FakeStick) -> None:
    stick.learned = {1}
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    assert not transmitter.register_channel(5, lambda resp: None)


def test_retry_after_serial_error(stick: FakeStick, mock_serial: Any) -> None:
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    received: list[dict[str, Any]] = []
    transmitter.register_channel(1, received.append)
    stick.write_errors = 2
    opened_before = len(mock_serial["opened"])

    transmitter.up(1)

    assert received[-1]["status"]
    # The port was reopened after each failure.
    assert len(mock_serial["opened"]) == opened_before + 2


def test_no_response(stick: FakeStick) -> None:
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    received: list[Any] = []
    transmitter.register_channel(1, received.append)
    stick.silent = True
    stick.commands.clear()
    with pytest.raises(EleroError):
        transmitter.up(1)
    assert received == []
    assert len(stick.commands) == 3


def test_closed_transmitter_refuses_commands(stick: FakeStick) -> None:
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    transmitter.close_serial()
    assert not transmitter.connected
    stick.commands.clear()
    with pytest.raises(EleroError):
        transmitter.up(1)
    assert stick.commands == []


def test_channel_16_is_ignored(stick: FakeStick) -> None:
    stick.learned = {1, 16}
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    assert transmitter.learned_channels == {1}


def test_info_top_position(stick: FakeStick) -> None:
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    received: list[dict[str, Any]] = []
    transmitter.register_channel(15, received.append)
    transmitter.info(15)
    assert received[-1]["status"] == INFO_TOP_POSITION_STOP


def test_remote_transmitter(stick: FakeStick, mock_serial: Any) -> None:
    transmitter = EleroRemoteTransmitter(SERIAL_NUMBER, "192.168.1.10:2000")
    transmitter.connect()
    assert mock_serial["opened"][-1]["port"] == "socket://192.168.1.10:2000"
    assert transmitter.learned_channels == set(range(1, 16))


def test_close_without_connection() -> None:
    EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER).close_serial()


def test_discover_sticks(ports: list[FakePort]) -> None:
    ports.append(FakePort("/dev/ttyUSB1", "123", "FTDI", "FT232R"))
    ports.append(FakePort("/dev/ttyACM0", None, None, None))
    sticks = discover_sticks()
    assert len(sticks) == 1
    assert sticks[0].serial_number == SERIAL_NUMBER
    assert sticks[0].path == DEVICE_PATH

    all_ports = list_serial_ports()
    assert [port.device for port in all_ports] == [
        "/dev/ttyUSB0",
        "/dev/ttyUSB1",
        "/dev/ttyACM0",
    ]
    assert all_ports[2].path == "/dev/ttyACM0"


def test_unanswered_attempt_is_logged(
    stick: FakeStick, caplog: pytest.LogCaptureFixture
) -> None:
    """Every attempt shows in the debug log, also one without an answer (#90)."""
    caplog.set_level(logging.DEBUG, logger="custom_components.elero")
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    respond = stick.respond
    answers = iter([b""])

    def lose_first_answer(data: bytes) -> bytes:
        response = respond(data)
        return next(answers, response)

    stick.respond = lose_first_answer  # type: ignore[method-assign]
    transmitter.send([1], PAYLOAD_DOWN)

    assert "No answer from transmitter" in caplog.text
    assert "'Down' ch(s) (1,), attempt 1" in caplog.text
    assert "attempt 2, waited" in caplog.text
    assert "s after the first attempt" in caplog.text


def test_status_query_deferred_for_timed_stop(stick: FakeStick) -> None:
    """No status query is written shortly before a timed STOP (#90).

    Commands are not held back, and the query goes out once it is forgotten.
    """
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    stick.commands.clear()
    transmitter.set_stop_deadline(4, time.monotonic() + 1.0)
    with pytest.raises(EleroQueryDeferred):
        transmitter.info(1)
    assert not stick.commands
    transmitter.send([1], PAYLOAD_DOWN)
    assert len(stick.commands) == 1
    # A STOP further away does not hold the query back.
    transmitter.set_stop_deadline(4, time.monotonic() + 10.0)
    transmitter.info(1)
    transmitter.set_stop_deadline(4, None)
    transmitter.info(1)
    assert len(stick.commands) == 3
