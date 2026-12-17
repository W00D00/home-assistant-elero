"""Protocol implementation for the Elero Centero USB Transmitter Stick.

All methods in this module are blocking (serial I/O) and must be run in the
executor when called from Home Assistant's event loop.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
import contextlib
from dataclasses import dataclass
import heapq
import itertools
import logging
import os
import threading
import time
from typing import Any

import serial
from serial.tools import list_ports

from .const import (
    DEFAULT_BAUDRATE,
    DEFAULT_BRAND,
    DEFAULT_BYTESIZE,
    DEFAULT_PARITY,
    DEFAULT_PRODUCT,
    DEFAULT_STOPBITS,
    MAX_CHANNEL,
    MIN_CHANNEL,
)

_LOGGER = logging.getLogger(__name__)

SERIAL_BY_ID = "/dev/serial/by-id"

# Header for all commands.
BYTE_HEADER = 0xAA

# Command lengths.
BYTE_LENGTH_2 = 0x02
BYTE_LENGTH_4 = 0x04
BYTE_LENGTH_5 = 0x05

# Easy commands.
COMMAND_CHECK = 0x4A
COMMAND_CHECK_TEXT = "Easy Check"
COMMAND_INFO = 0x4E
COMMAND_INFO_TEXT = "Info"
COMMAND_SEND = 0x4C

# Response lengths.
RESPONSE_LENGTH_CHECK = 6
RESPONSE_LENGTH_INFO = 7
RESPONSE_LENGTH_SEND = 7

# Payloads.
PAYLOAD_DOWN = 0x40
PAYLOAD_INTERMEDIATE_POS = 0x44
PAYLOAD_STOP = 0x10
PAYLOAD_UP = 0x20
PAYLOAD_VENTILATION_POS_TILTING = 0x24
# "Button released": sent by the light platform right after UP or DOWN, so a
# switching or dimming receiver sees a short button press (like a remote).
# Covers never send it. Idea and protocol detail: matrixx567 (light branch).
PAYLOAD_BUTTON_RELEASED = 0x00

PAYLOAD_TEXT = {
    PAYLOAD_DOWN: "Down",
    PAYLOAD_INTERMEDIATE_POS: "Intermediate position",
    PAYLOAD_STOP: "Stop",
    PAYLOAD_UP: "Up",
    PAYLOAD_VENTILATION_POS_TILTING: "Tilt/ventilation",
    PAYLOAD_BUTTON_RELEASED: "Button released",
}

# Status values of the receivers.
INFO_BLOCKING = "blocking"
INFO_BOTTOM_POSITION_STOP = "bottom position stop"
INFO_BOTTOM_POS_STOP_WICH_INT_POS = "bottom position stop wich is intermediate position"
INFO_INTERMEDIATE_POSITION_STOP = "intermediate position stop"
INFO_MOVING_DOWN = "moving down"
INFO_MOVING_UP = "moving up"
INFO_NO_INFORMATION = "no information"
INFO_OVERHEATED = "overheated"
INFO_START_TO_MOVE_DOWN = "start to move down"
INFO_START_TO_MOVE_UP = "start to move up"
INFO_STOPPED_IN_UNDEFINED_POSITION = "stopped in undefined position"
INFO_SWITCHING_DEVICE_SWITCHED_OFF = "switching device switched off"
INFO_SWITCHING_DEVICE_SWITCHED_ON = "switching device switched on"
INFO_TILT_VENTILATION_POS_STOP = "tilt ventilation position stop"
INFO_TIMEOUT = "timeout"
INFO_TOP_POSITION_STOP = "top position stop"
INFO_TOP_POS_STOP_WICH_TILT_POS = "top position stop wich is tilt position"
INFO_UNKNOWN = "unknown response"

INFO = {
    0x00: INFO_NO_INFORMATION,
    0x01: INFO_TOP_POSITION_STOP,
    0x02: INFO_BOTTOM_POSITION_STOP,
    0x03: INFO_INTERMEDIATE_POSITION_STOP,
    0x04: INFO_TILT_VENTILATION_POS_STOP,
    0x05: INFO_BLOCKING,
    0x06: INFO_OVERHEATED,
    0x07: INFO_TIMEOUT,
    0x08: INFO_START_TO_MOVE_UP,
    0x09: INFO_START_TO_MOVE_DOWN,
    0x0A: INFO_MOVING_UP,
    0x0B: INFO_MOVING_DOWN,
    0x0D: INFO_STOPPED_IN_UNDEFINED_POSITION,
    0x0E: INFO_TOP_POS_STOP_WICH_TILT_POS,
    0x0F: INFO_BOTTOM_POS_STOP_WICH_INT_POS,
    0x10: INFO_SWITCHING_DEVICE_SWITCHED_OFF,
    0x11: INFO_SWITCHING_DEVICE_SWITCHED_ON,
}

ResponseCallback = Callable[[dict[str, Any]], None]

# Attempts per command (each waits up to the 2 s serial timeout).
ATTEMPTS = 3


# Priorities of the serial line, higher first. A STOP beats every other
# command, any command beats the status queries.
PRIORITY_STOP = 30
PRIORITY_COMMAND = 20
PRIORITY_INFO = 0

# A status query holds the serial line until the receiver answers (up to the
# 2 s serial timeout), and a STOP cannot interrupt it. No status query is
# written this many seconds before a timed STOP (set position of a cover, end
# of a dimming hold), so the STOP is written on time. Checked before every
# attempt, also before the retry of a query that started earlier (issue #90).
STOP_GUARD = 2.5
# The guard lasts until the STOP is sent (the deadline is then forgotten),
# also when the line was busy and the STOP is late. A deadline this many
# seconds overdue is left out, so a STOP that never ends cannot stop the
# status queries for good (a STOP takes at most 3 attempts of 2 s).
STOP_GUARD_STALE = 15.0
# A deferred query is asked again this long after the STOP was due or sent.
STOP_GUARD_AFTER = 0.2


class EleroError(Exception):
    """Raised when the transmitter cannot be reached."""


class EleroQueryDeferred(Exception):
    """A status query was not written because a timed STOP is due soon.

    Not a communication error: the receiver is asked again later.
    """


@dataclass(frozen=True)
class DiscoveredStick:
    """A locally connected Elero Transmitter Stick."""

    device: str
    serial_number: str
    by_id: str | None

    @property
    def path(self) -> str:
        """Return the stable device path (by-id link if available)."""
        return self.by_id or self.device


def _serial_by_id(device: str) -> str | None:
    """Return the /dev/serial/by-id link pointing to the given device."""
    if not os.path.isdir(SERIAL_BY_ID):
        return None
    real = os.path.realpath(device)
    for name in os.listdir(SERIAL_BY_ID):
        link = os.path.join(SERIAL_BY_ID, name)
        if os.path.realpath(link) == real:
            return link
    return None


def is_elero_port(port: Any) -> bool:
    """Return True if a pyserial ListPortInfo looks like an Elero stick."""
    return bool(
        port
        and port.manufacturer
        and DEFAULT_BRAND in port.manufacturer.lower()
        and port.product
        and DEFAULT_PRODUCT in port.product
        and port.serial_number
    )


def discover_sticks() -> list[DiscoveredStick]:
    """Return all locally connected Elero Transmitter Sticks."""
    return [
        DiscoveredStick(port.device, port.serial_number, _serial_by_id(port.device))
        for port in list_ports.comports()
        if is_elero_port(port)
    ]


def list_serial_ports() -> list[DiscoveredStick]:
    """Return all serial ports (Elero sticks first) for manual selection."""
    sticks = discover_sticks()
    known = {stick.device for stick in sticks}
    others = [
        DiscoveredStick(
            port.device, port.serial_number or "", _serial_by_id(port.device)
        )
        for port in list_ports.comports()
        if port.device not in known
    ]
    return sticks + others


def _since_first(first: float | None, now: float | None = None) -> str:
    """Return ", written X s after the first attempt" for retries (debug log)."""
    if first is None:
        return ""
    elapsed = (time.monotonic() if now is None else now) - first
    if elapsed <= 0:
        return ""
    return f", written {elapsed:.2f} s after the first attempt"


def stop_guard_delay(deadlines: Iterable[float], now: float) -> float | None:
    """Return how long a status query must wait for timed STOPs, or None.

    A STOP that is due within STOP_GUARD, or overdue but not yet sent,
    holds the queries back (see STOP_GUARD_STALE).
    """
    due = [
        deadline
        for deadline in deadlines
        if now - STOP_GUARD_STALE <= deadline <= now + STOP_GUARD
    ]
    if not due:
        return None
    return max(max(due) - now, 0.0) + STOP_GUARD_AFTER


class PriorityLock:
    """A lock that is handed over by priority instead of arrival order.

    When the lock is released, the waiter with the highest priority gets it;
    waiters with the same priority get it in arrival order. So a command that
    arrives while several status queries wait for the serial line is the next
    one on the line.
    """

    def __init__(self) -> None:
        """Initialize a free lock."""
        self._cond = threading.Condition()
        self._held = False
        self._waiters: list[tuple[int, int]] = []
        self._counter = itertools.count()

    def acquire(self, priority: int) -> None:
        """Wait until the lock is free and no more urgent waiter is left."""
        with self._cond:
            ticket = (-priority, next(self._counter))
            heapq.heappush(self._waiters, ticket)
            while self._held or self._waiters[0] != ticket:
                self._cond.wait()
            heapq.heappop(self._waiters)
            self._held = True

    def release(self) -> None:
        """Release the lock and wake up the waiters."""
        with self._cond:
            self._held = False
            self._cond.notify_all()

    @contextlib.contextmanager
    def hold(self, priority: int) -> Iterator[None]:
        """Hold the lock with the given priority."""
        self.acquire(priority)
        try:
            yield
        finally:
            self.release()


def channels_to_bytes(channels: Iterable[int]) -> tuple[int, int]:
    """Return the (upper, lower) channel bit mask bytes for the given channels."""
    mask = 0
    for channel in channels:
        if not MIN_CHANNEL <= channel <= MAX_CHANNEL:
            raise ValueError(f"Invalid Elero channel: {channel}")
        mask |= 1 << (channel - 1)
    return (mask >> 8) & 0xFF, mask & 0xFF


def bytes_to_channels(upper: int, lower: int) -> set[int]:
    """Return the set of channels encoded in the (upper, lower) mask bytes."""
    mask = (upper << 8) | lower
    return {bit + 1 for bit in range(16) if (mask >> bit) & 1}


def calculate_checksum(*args: int) -> int:
    """Calculate the checksum: the sum of all bytes (header to CS) must be 0x00."""
    return (256 - sum(args)) % 256


class EleroTransmitter:
    """Representation of an Elero Centero USB Transmitter Stick."""

    def __init__(
        self,
        serial_device: str | None,
        serial_number: str,
        baudrate: int = DEFAULT_BAUDRATE,
        bytesize: int = DEFAULT_BYTESIZE,
        parity: str = DEFAULT_PARITY,
        stopbits: int = DEFAULT_STOPBITS,
    ) -> None:
        """Initialize an Elero transmitter."""
        self._port = serial_device
        self._serial_number = serial_number
        self._baudrate = baudrate
        self._bytesize = bytesize
        self._parity = parity
        self._stopbits = stopbits
        # Serialises the access to the stick: commands first, see PriorityLock.
        self._lock = PriorityLock()
        # Guards _pending_info, the channels with a status query that still
        # waits for the serial line.
        self._pending_lock = threading.Lock()
        self._pending_info: set[int] = set()
        self._serial: serial.SerialBase | None = None
        self._learned_channels: set[int] = set()
        self._callbacks: dict[int, ResponseCallback] = {}
        self._closed = False
        # Monotonic times of the timed STOPs ahead, by channel (set from the
        # event loop, read by the status queries in the executor).
        self._stop_lock = threading.Lock()
        self._stop_deadlines: dict[int, float] = {}

    @property
    def serial_number(self) -> str:
        """Return the serial number of the transmitter."""
        return self._serial_number

    @property
    def learned_channels(self) -> set[int]:
        """Return the channels taught to the transmitter."""
        return set(self._learned_channels)

    @property
    def connected(self) -> bool:
        """Return True if the serial connection is open."""
        return self._serial is not None and not self._closed

    def get_serial_number(self) -> str:
        """Return the serial number of the transmitter (legacy API)."""
        return self._serial_number

    def get_transmitter_state(self) -> bool:
        """Return whether the transmitter is usable (legacy API)."""
        return self.connected

    def connect(self) -> None:
        """Open the serial connection and read the learned channels.

        Raises EleroError if the stick cannot be reached.
        """
        self.init_serial_port()
        if not self._serial:
            raise EleroError(f"Unable to open the transmitter '{self._serial_number}'")
        try:
            self.check()
        except EleroError:
            self._close_handle()
            raise

    def init_serial(self) -> None:
        """Set up the serial connection and get learned channels (legacy API)."""
        self.init_serial_port()
        if self._serial:
            try:
                self.check()
            except EleroError as err:
                _LOGGER.error("%s", err)

    def _close_handle(self) -> None:
        """Close the current serial handle, ignoring errors."""
        if self._serial is not None:
            with contextlib.suppress(serial.SerialException, OSError):
                self._serial.close()
            self._serial = None

    def init_serial_port(self) -> None:
        """Open the serial port to the transmitter."""
        self._close_handle()
        try:
            self._serial = serial.Serial(
                self._port,
                self._baudrate,
                self._bytesize,
                self._parity,
                self._stopbits,
                timeout=2,
                write_timeout=2,
            )
        except (serial.SerialException, ValueError) as exc:
            _LOGGER.error(
                "Unable to open serial port '%s' for transmitter '%s': %s",
                self._port,
                self._serial_number,
                exc,
            )
            self._serial = None

    def close_serial(self) -> None:
        """Close the serial connection for good.

        Commands that are still queued afterwards fail instead of reopening
        the port.
        """
        with self._lock.hold(PRIORITY_STOP):
            self._closed = True
            self._close_handle()

    def register_channel(self, channel: int, callback: ResponseCallback) -> bool:
        """Register the response callback of a channel.

        Returns False if the channel is not taught to the transmitter.
        """
        self._callbacks[channel] = callback
        if channel not in self._learned_channels:
            # The integration reports it as a repair issue, see __init__.py.
            _LOGGER.debug(
                "The channel %s is not taught to the transmitter '%s'",
                channel,
                self._serial_number,
            )
            return False
        return True

    def unregister_channel(self, channel: int) -> None:
        """Remove the response callback of a channel."""
        self._callbacks.pop(channel, None)

    def set_channel(self, channel: int, obj: ResponseCallback) -> bool:
        """Register a channel callback (legacy API)."""
        return self.register_channel(channel, obj)

    # Commands -----------------------------------------------------------

    def check(self, priority: int = PRIORITY_COMMAND) -> None:
        """Read the learned channels ("Easy Check").

        Only the stick is asked, not the receivers. The periodic re-check of
        the integration uses PRIORITY_INFO, so it waits behind commands.
        """
        self._process_command(
            COMMAND_CHECK_TEXT,
            [BYTE_HEADER, BYTE_LENGTH_2, COMMAND_CHECK],
            (),
            RESPONSE_LENGTH_CHECK,
            priority=priority,
        )

    def set_stop_deadline(self, channel: int, due_in: float | None) -> None:
        """Note a timed STOP due in this many seconds, or with None forget it."""
        with self._stop_lock:
            if due_in is None:
                self._stop_deadlines.pop(channel, None)
            else:
                self._stop_deadlines[channel] = time.monotonic() + due_in

    def stop_guard(self) -> float | None:
        """Return the seconds a status query must wait for a STOP, or None.

        Any timed STOP on this stick counts: they all share the serial line.
        """
        now = time.monotonic()
        with self._stop_lock:
            deadlines = list(self._stop_deadlines.values())
        return stop_guard_delay(deadlines, now)

    def info(self, channel: int) -> None:
        """Request the state of a single channel ("Easy Info").

        Status queries wait behind commands. If a query of the same channel
        is already waiting for the serial line, this one is dropped: the
        waiting query brings the same, fresh state.
        """
        upper, lower = channels_to_bytes([channel])
        with self._pending_lock:
            if channel in self._pending_info:
                _LOGGER.debug(
                    "Skipped '%s' to transmitter '%s' ch %s, "
                    "the same query is already waiting",
                    COMMAND_INFO_TEXT,
                    self._serial_number,
                    channel,
                )
                return
            self._pending_info.add(channel)
        self._process_command(
            COMMAND_INFO_TEXT,
            [BYTE_HEADER, BYTE_LENGTH_4, COMMAND_INFO, upper, lower],
            (channel,),
            RESPONSE_LENGTH_INFO,
            priority=PRIORITY_INFO,
            on_start=lambda: self._info_started(channel),
            deferrable=True,
        )

    def _info_started(self, channel: int) -> None:
        """Mark the query of a channel as no longer waiting."""
        with self._pending_lock:
            self._pending_info.discard(channel)

    def send(self, channels: Iterable[int], payload: int) -> float | None:
        """Send a command to one or more channels at once ("Easy Send").

        The channels are addressed with one radio telegram using the channel
        bit mask of the protocol, i.e. this is a real Elero group command.

        The stick does not confirm a telegram for several channels, the covers
        move anyway. A group command is therefore sent once and a missing
        confirmation is not an error; the states come from the next poll.

        Returns the monotonic time (time.monotonic) when the telegram was
        first written to the stick, None if it was not written. The receivers
        act on it right away, while the answer of the stick comes later; if
        an attempt got no answer, the first one is taken (see
        _send_with_retries).
        """
        channels = tuple(sorted(set(channels)))
        upper, lower = channels_to_bytes(channels)
        return self._process_command(
            PAYLOAD_TEXT.get(payload, hex(payload)),
            [BYTE_HEADER, BYTE_LENGTH_5, COMMAND_SEND, upper, lower, payload],
            channels,
            RESPONSE_LENGTH_SEND,
            require_response=len(channels) == 1,
            priority=PRIORITY_STOP if payload == PAYLOAD_STOP else PRIORITY_COMMAND,
        )

    def up(self, channel: int) -> None:
        """Open the cover."""
        self.send([channel], PAYLOAD_UP)

    def down(self, channel: int) -> None:
        """Close the cover."""
        self.send([channel], PAYLOAD_DOWN)

    def stop(self, channel: int) -> None:
        """Stop the cover."""
        self.send([channel], PAYLOAD_STOP)

    def intermediate(self, channel: int) -> None:
        """Move the cover into the intermediate position."""
        self.send([channel], PAYLOAD_INTERMEDIATE_POS)

    def ventilation_tilting(self, channel: int) -> None:
        """Move the cover into the ventilation/tilting position."""
        self.send([channel], PAYLOAD_VENTILATION_POS_TILTING)

    def button_released(self, channel: int) -> None:
        """Release the button after UP or DOWN (used by lights only).

        A missing confirmation is not an error and the command is not
        repeated: the receiver state comes from the answer to UP or DOWN.
        """
        upper, lower = channels_to_bytes([channel])
        self._process_command(
            PAYLOAD_TEXT[PAYLOAD_BUTTON_RELEASED],
            [
                BYTE_HEADER,
                BYTE_LENGTH_5,
                COMMAND_SEND,
                upper,
                lower,
                PAYLOAD_BUTTON_RELEASED,
            ],
            (channel,),
            RESPONSE_LENGTH_SEND,
            require_response=False,
        )

    # Internals ----------------------------------------------------------

    def _process_command(
        self,
        command_text: str,
        int_list: list[int],
        channels: tuple[int, ...],
        resp_length: int,
        *,
        require_response: bool = True,
        priority: int = PRIORITY_COMMAND,
        on_start: Callable[[], None] | None = None,
        deferrable: bool = False,
    ) -> float | None:
        """Send a command and dispatch the response, with retries.

        Raises EleroError if the transmitter did not answer. Without
        require_response, a command the stick sent but did not confirm is
        neither repeated nor an error.

        The serial line is taken with the given priority for each attempt
        separately, so a more urgent command can go between two attempts.
        on_start is called once the line is taken for the first time.
        Returns the monotonic time the first attempt was written to the
        stick. A deferrable command (status query) is not written while a
        timed STOP is due soon, see stop_guard: EleroQueryDeferred is raised
        instead.
        """
        int_list = [*int_list, calculate_checksum(*int_list)]
        bytes_data = bytes(int_list)

        try:
            return self._send_with_retries(
                command_text,
                bytes_data,
                channels,
                resp_length,
                require_response=require_response,
                priority=priority,
                on_start=on_start,
                deferrable=deferrable,
            )
        finally:
            if on_start is not None:
                # Also when the line was never taken, e.g. closed stick.
                on_start()

    def _send_with_retries(
        self,
        command_text: str,
        bytes_data: bytes,
        channels: tuple[int, ...],
        resp_length: int,
        *,
        require_response: bool,
        priority: int,
        on_start: Callable[[], None] | None,
        deferrable: bool,
    ) -> float | None:
        """Run the attempts of _process_command.

        Returns the monotonic time the first attempt was written. A receiver
        may act on a telegram whose answer the stick did not get (the
        answer comes from the receiver), so an unanswered attempt most likely
        moved or stopped the cover already, and the retry only repeats it.
        """
        written_at: float | None = None
        # The first attempt that was written to the stick.
        first_written_at: float | None = None
        for attempt in range(1, ATTEMPTS + 1):
            # Timing for the debug log: waiting for the line, then the answer.
            asked_at = time.monotonic()
            try:
                with self._lock.hold(priority):
                    line_wait = time.monotonic() - asked_at
                    if on_start is not None:
                        on_start()
                        on_start = None
                    if self._closed:
                        raise EleroError(
                            f"The transmitter '{self._serial_number}' is closed"
                        )
                    if deferrable and (wait := self.stop_guard()) is not None:
                        # Checked with the line taken, right before writing:
                        # a STOP that is queued now gets the line next.
                        _LOGGER.debug(
                            "Deferred '%s' to transmitter '%s' ch(s) %s, "
                            "attempt %s: a timed stop is due, %.1f s to wait",
                            command_text,
                            self._serial_number,
                            channels,
                            attempt,
                            wait,
                        )
                        raise EleroQueryDeferred(wait)
                    try:
                        if self._serial is None:
                            raise serial.SerialException("Serial port is not open")
                        if not self._serial.is_open:
                            self._serial.open()
                        # Drop stale bytes, e.g. further answers of a group command.
                        self._serial.reset_input_buffer()
                        written_at = time.monotonic()
                        self._serial.write(bytes_data)
                        if first_written_at is None:
                            first_written_at = written_at
                        ser_resp = self._serial.read(resp_length)
                        answer_time = time.monotonic() - written_at
                    except (serial.SerialException, OSError):
                        # Reconnect while holding the lock, then retry.
                        self.init_serial_port()
                        raise
            except (serial.SerialException, OSError) as exc:
                _LOGGER.debug(
                    "Problem communicating with transmitter '%s' command '%s' "
                    "ch(s) %s attempt %s%s: %s",
                    self._serial_number,
                    command_text,
                    channels,
                    attempt,
                    _since_first(first_written_at, written_at),
                    exc,
                )
                continue

            if not ser_resp and require_response:
                _LOGGER.debug(
                    "No answer from transmitter '%s' to '%s' ch(s) %s, attempt %s, "
                    "written %.2f s after the first attempt, waited %.2f s for "
                    "the line, gave up after %.2f s",
                    self._serial_number,
                    command_text,
                    channels,
                    attempt,
                    written_at - first_written_at
                    if written_at is not None and first_written_at is not None
                    else 0.0,
                    line_wait,
                    answer_time,
                )
                continue
            if not ser_resp:
                if not require_response:
                    _LOGGER.debug(
                        "Sent '%s' to transmitter '%s' ch(s) %s, serial command %s, "
                        "no confirmation (expected for group commands)",
                        command_text,
                        self._serial_number,
                        channels,
                        bytes_data.hex(),
                    )
                    return first_written_at
                continue

            resp = self._parse_response(ser_resp, channels)
            _LOGGER.debug(
                "Sent '%s' to transmitter '%s' ch(s) %s, serial command %s, "
                "response %s, status '%s' from ch(s) %s, attempt %s, "
                "waited %.2f s for the line, answer after %.2f s%s",
                command_text,
                self._serial_number,
                channels,
                bytes_data.hex(),
                ser_resp.hex(),
                resp["status"],
                sorted(resp["chs"]),
                attempt,
                line_wait,
                answer_time,
                _since_first(first_written_at, written_at),
            )
            if command_text == COMMAND_CHECK_TEXT:
                # Channel 16 is not usable on the stick.
                self._learned_channels = {
                    ch for ch in resp["chs"] if MIN_CHANNEL <= ch <= MAX_CHANNEL
                }
                _LOGGER.debug(
                    "The taught channels on the transmitter '%s' are %s",
                    self._serial_number,
                    sorted(self._learned_channels),
                )
            else:
                self._dispatch_response(resp)
            return first_written_at

        raise EleroError(
            f"No response from transmitter '{self._serial_number}' to "
            f"'{command_text}' for ch(s) {list(channels)}"
        )

    def _dispatch_response(self, resp: dict[str, Any]) -> None:
        """Call back each channel contained in the response."""
        for channel in resp["chs"]:
            callback = self._callbacks.get(channel)
            if callback is None:
                _LOGGER.debug(
                    "Response for unregistered channel %s on transmitter '%s'",
                    channel,
                    self._serial_number,
                )
                continue
            callback(resp)

    def _parse_response(
        self, ser_resp: bytes, channels: tuple[int, ...]
    ) -> dict[str, Any]:
        """Parse the serial data as a response."""
        response: dict[str, Any] = {
            "bytes": ser_resp,
            "header": None,
            "length": None,
            "command": None,
            "chs": set(),
            "status": None,
            "cs": None,
        }
        if len(ser_resp) < 5:
            _LOGGER.error(
                "Transmitter '%s' ch(s) %s: short response %s",
                self._serial_number,
                channels,
                ser_resp.hex(),
            )
            response["status"] = INFO_UNKNOWN
            return response

        response["header"] = ser_resp[0]
        response["length"] = ser_resp[1]
        response["command"] = ser_resp[2]
        response["chs"] = bytes_to_channels(ser_resp[3], ser_resp[4])

        if len(ser_resp) == RESPONSE_LENGTH_CHECK:
            response["cs"] = ser_resp[5]
        elif len(ser_resp) == RESPONSE_LENGTH_SEND:
            response["status"] = INFO.get(ser_resp[5], INFO_UNKNOWN)
            if response["status"] == INFO_UNKNOWN:
                _LOGGER.error(
                    "Transmitter '%s' ch(s) %s: unknown status 0x%X",
                    self._serial_number,
                    channels,
                    ser_resp[5],
                )
            response["cs"] = ser_resp[6]
        else:
            _LOGGER.error(
                "Transmitter '%s' ch(s) %s: unknown response %s",
                self._serial_number,
                channels,
                ser_resp.hex(),
            )
            response["status"] = INFO_UNKNOWN
        return response


class EleroRemoteTransmitter(EleroTransmitter):
    """A remotely connected Elero Transmitter Stick (e.g. via ser2net)."""

    def __init__(self, serial_number: str, address: str) -> None:
        """Initialize the remote transmitter."""
        super().__init__(None, serial_number)
        self._address = address

    def init_serial_port(self) -> None:
        """Open the network connection to the transmitter."""
        self._close_handle()
        url = f"socket://{self._address}"
        # https://pyserial.readthedocs.io/en/latest/url_handlers.html#urls
        try:
            self._serial = serial.serial_for_url(url, timeout=2, write_timeout=2)
            _LOGGER.info(
                "Elero Transmitter Stick '%s' is connected via '%s'",
                self._serial_number,
                self._address,
            )
        except (serial.SerialException, ValueError) as exc:
            _LOGGER.error(
                "Unable to connect to remote transmitter '%s' (%s): %s",
                self._serial_number,
                url,
                exc,
            )
            self._serial = None
