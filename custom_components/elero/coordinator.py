"""Polling of the Elero receivers of one transmitter.

One DataUpdateCoordinator per transmitter (stick) asks every configured and
taught channel for its state, one after another, every 60 seconds. The
receivers never report a change on their own, so polling is the only way to
see a cover moved by a remote or a wall switch.

A receiver that moves is polled every 2 seconds instead, alone, so its end
position shows up within seconds. Commands and status queries share the one
serial line; the transmitter hands it to commands first (see transmitter.py).

The data is the last state of every channel. A response to a command and a
fast poll update one channel and notify the entities without restarting the
60 second cycle.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from functools import partial
import logging
import threading
from typing import TYPE_CHECKING, Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN, SCAN_INTERVAL_SECONDS
from .transmitter import (
    INFO_MOVING_DOWN,
    INFO_MOVING_UP,
    INFO_START_TO_MOVE_DOWN,
    INFO_START_TO_MOVE_UP,
    EleroError,
    EleroQueryDeferred,
    EleroTransmitter,
    stop_guard_delay,
)

if TYPE_CHECKING:
    from . import EleroConfigEntry

_LOGGER = logging.getLogger(__name__)

# While a receiver moves, it is polled this often instead of every scan
# interval, so the end position shows up within seconds.
FAST_POLL_INTERVAL = timedelta(seconds=2)
# A full run takes well under a minute. A receiver that still reports moving
# after this many fast polls is left to the normal polling.
FAST_POLL_MAX = 60

MOVING_STATES = frozenset(
    {INFO_START_TO_MOVE_UP, INFO_MOVING_UP, INFO_START_TO_MOVE_DOWN, INFO_MOVING_DOWN}
)


@dataclass(frozen=True)
class ChannelState:
    """The last known state of the receiver on one channel.

    A new object is stored for every change; serial counts the responses, so
    an entity can tell a new response from an unchanged one.
    """

    status: str | None = None
    reachable: bool = True
    serial: int = 0


@dataclass
class _FastPoll:
    """Fast polling of one channel."""

    left: int = FAST_POLL_MAX
    cancel: CALLBACK_TYPE | None = field(default=None)


class EleroCoordinator(DataUpdateCoordinator[dict[int, ChannelState]]):
    """Poll the receivers of one transmitter."""

    config_entry: EleroConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: EleroConfigEntry,
        transmitter: EleroTransmitter,
        channels: list[int],
    ) -> None:
        """Initialize the coordinator for the configured channels."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} transmitter {transmitter.serial_number}",
            update_interval=timedelta(seconds=SCAN_INTERVAL_SECONDS),
        )
        self.transmitter = transmitter
        self.channels = sorted(set(channels))
        self.data = {channel: ChannelState() for channel in self.channels}
        self._fast_polls: dict[int, _FastPoll] = {}
        self._responses: deque[tuple[int, str]] = deque()
        self._responses_lock = threading.Lock()
        self._stopped = False
        # Loop times of the timed STOPs ahead, by channel, with the token of
        # the one who set it (see async_set_stop_deadline).
        self._stop_deadlines: dict[int, tuple[float, object]] = {}
        # Polls that wait for a timed STOP, by channel.
        self._delayed_polls: dict[int, CALLBACK_TYPE] = {}
        for channel in self.channels:
            transmitter.register_channel(
                channel, partial(self._response_from_executor, channel)
            )

    # States ---------------------------------------------------------------

    def status(self, channel: int) -> str | None:
        """Return the last Elero state of a channel."""
        state = self.data.get(channel)
        return state.status if state else None

    def channel_available(self, channel: int) -> bool:
        """Return True if the receiver of the channel can be reached.

        The stick must be connected, the channel taught to it, the receiver
        must answer and the last polling cycle must have worked.
        """
        state = self.data.get(channel)
        return (
            self.last_update_success
            and state is not None
            and state.reachable
            and self.transmitter.connected
            and channel in self.transmitter.learned_channels
        )

    def _response_from_executor(self, channel: int, response: dict[str, Any]) -> None:
        """Queue a response of the transmitter (called in the executor).

        The queue is processed on the event loop: right after the command or
        query that brought the response returned (so the answer replaces the
        optimistic state of a command), or soon after, whichever comes first.
        """
        with self._responses_lock:
            self._responses.append((channel, response["status"]))
        self.hass.loop.call_soon_threadsafe(self.async_process_responses)

    @callback
    def async_process_responses(self) -> None:
        """Take over the queued responses, in the order they arrived."""
        while True:
            with self._responses_lock:
                if not self._responses:
                    return
                channel, status = self._responses.popleft()
            self.async_set_response(channel, status)

    @callback
    def async_set_response(self, channel: int, status: str) -> None:
        """Store a reported state and notify the entities.

        A response proves that the receiver answers. Moving receivers are
        polled again soon.
        """
        if self._stopped:
            return
        previous = self.data.get(channel, ChannelState())
        if not previous.reachable:
            _LOGGER.info(
                "Elero receiver on channel %s of transmitter '%s' is available again",
                channel,
                self.transmitter.serial_number,
            )
        self.data[channel] = ChannelState(
            status=status, reachable=True, serial=previous.serial + 1
        )
        self.async_update_listeners()
        self.async_request_fast_poll(channel, moving=status in MOVING_STATES)

    @callback
    def async_set_unreachable(self, channel: int, err: Exception) -> None:
        """Mark a receiver as not answering until it answers again.

        Logged once when it becomes unavailable, not on every failed poll.
        """
        previous = self.data.get(channel, ChannelState())
        if previous.reachable:
            _LOGGER.info(
                "Elero receiver on channel %s of transmitter '%s' is unavailable: %s",
                channel,
                self.transmitter.serial_number,
                err,
            )
            self.data[channel] = replace(previous, reachable=False)
        self.async_update_listeners()

    # Polling ----------------------------------------------------------------

    async def _async_update_data(self) -> dict[int, ChannelState]:
        """Poll all taught channels one after another."""
        if not self.transmitter.learned_channels:
            # The check at connect failed, e.g. the stick was busy.
            try:
                await self.hass.async_add_executor_job(self.transmitter.check)
            except EleroError as err:
                raise UpdateFailed(
                    translation_domain=DOMAIN,
                    translation_key="update_failed",
                    translation_placeholders={
                        "transmitter": self.transmitter.serial_number,
                        "error": str(err),
                    },
                ) from err
        learned = self.transmitter.learned_channels
        # Not taught channels are skipped (see the repair issue): a query
        # would only block the serial line until it times out.
        polled = [channel for channel in self.channels if channel in learned]
        errors: list[EleroError] = []
        for channel in polled:
            if self._stopped:
                break
            if self._stop_guard(channel) is not None:
                # Polled again in the next cycle (or fast, if it moves).
                continue
            if (err := await self._async_poll(channel)) is not None:
                errors.append(err)
        if polled and len(errors) == len(polled):
            # Not a single receiver answered: the stick is the problem.
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={
                    "transmitter": self.transmitter.serial_number,
                    "error": str(errors[-1]),
                },
            )
        return self.data

    @callback
    def async_set_stop_deadline(
        self, channel: int, deadline: float | None, token: object = None
    ) -> object:
        """Note a timed STOP ahead (loop time), or with None forget it.

        No status query starts shortly before it (see STOP_GUARD): a single
        query is done after the STOP, a query of the 60 second cycle is
        skipped. The transmitter checks it again before every attempt of a
        query that already runs, e.g. a retry after an unanswered attempt.
        The guard lasts until the deadline is forgotten, i.e. until the STOP
        is sent, also when it is late.

        Returns a token. Forgetting with a token leaves a newer deadline of
        the channel alone (an old STOP that ends after a new one was set).
        """
        if deadline is None:
            current = self._stop_deadlines.get(channel)
            if current is not None and (token is None or current[1] is token):
                del self._stop_deadlines[channel]
                self.transmitter.set_stop_deadline(channel, None)
            return token
        token = object()
        self._stop_deadlines[channel] = (deadline, token)
        self.transmitter.set_stop_deadline(channel, deadline - self.hass.loop.time())
        return token

    def _stop_guard(self, channel: int) -> float | None:
        """Return the seconds a query must wait for a timed STOP, or None."""
        delay = stop_guard_delay(
            (deadline for deadline, _ in self._stop_deadlines.values()),
            self.hass.loop.time(),
        )
        if delay is None:
            return None
        _LOGGER.debug(
            "Transmitter '%s': status query of ch %s waits %.1f s for a timed stop",
            self.transmitter.serial_number,
            channel,
            delay,
        )
        return delay

    async def _async_poll(self, channel: int) -> EleroError | None:
        """Ask one receiver for its state; the answer arrives as a response."""
        try:
            await self.hass.async_add_executor_job(self.transmitter.info, channel)
        except EleroQueryDeferred as deferred:
            # Not an error: asked again once the timed STOP is out.
            self.async_process_responses()
            self._async_schedule_poll(channel, float(deferred.args[0]))
            return None
        except EleroError as err:
            self.async_process_responses()
            self.async_set_unreachable(channel, err)
            return err
        self.async_process_responses()
        return None

    async def async_poll_channel(self, channel: int) -> None:
        """Poll one channel now, e.g. for homeassistant.update_entity.

        Right before a timed STOP, the query is done after it instead.
        """
        if (delay := self._stop_guard(channel)) is not None:
            self._async_schedule_poll(channel, delay)
            return
        if channel in self.transmitter.learned_channels:
            await self._async_poll(channel)
        self.async_update_listeners()

    @callback
    def _async_schedule_poll(self, channel: int, delay: float) -> None:
        """Poll a channel after a timed STOP that is due soon.

        One delayed poll per channel: further requests (fast polls, end
        polls, update_entity) are covered by the one that is waiting.
        """
        if self._stopped or channel in self._delayed_polls:
            return
        self._delayed_polls[channel] = async_call_later(
            self.hass, delay, partial(self._async_delayed_poll, channel)
        )

    @callback
    def _async_delayed_poll(self, channel: int, _now: datetime) -> None:
        self._delayed_polls.pop(channel, None)
        if self._stopped:
            return
        self.config_entry.async_create_background_task(
            self.hass,
            self.async_poll_channel(channel),
            name=f"{self.name} delayed poll channel {channel}",
        )

    @callback
    def async_request_fast_poll(
        self, channel: int, moving: bool, restart: bool = False
    ) -> None:
        """Poll a channel again soon while its receiver moves.

        A command restarts fast polling with a fresh budget; a response keeps
        it going while the receiver reports moving.
        """
        fast_poll = self._fast_polls.setdefault(channel, _FastPoll())
        if restart or not moving:
            fast_poll.left = FAST_POLL_MAX
        if (
            not moving
            or self._stopped
            or fast_poll.cancel is not None
            or fast_poll.left <= 0
        ):
            return
        fast_poll.cancel = async_call_later(
            self.hass, FAST_POLL_INTERVAL, partial(self._async_fast_poll, channel)
        )

    @callback
    def _async_fast_poll(self, channel: int, _now: datetime) -> None:
        fast_poll = self._fast_polls[channel]
        fast_poll.cancel = None
        fast_poll.left -= 1
        if self._stopped:
            return
        self.config_entry.async_create_background_task(
            self.hass,
            self.async_poll_channel(channel),
            name=f"{self.name} fast poll channel {channel}",
        )

    def fast_polling(self) -> list[int]:
        """Return the channels polled fast right now (for diagnostics)."""
        return sorted(
            channel
            for channel, fast_poll in self._fast_polls.items()
            if fast_poll.cancel is not None
        )

    async def async_shutdown(self) -> None:
        """Stop polling and unregister the channels from the transmitter."""
        self._stopped = True
        for fast_poll in self._fast_polls.values():
            if fast_poll.cancel is not None:
                fast_poll.cancel()
                fast_poll.cancel = None
        for cancel in self._delayed_polls.values():
            cancel()
        self._delayed_polls.clear()
        for channel in self.channels:
            self.transmitter.unregister_channel(channel)
        await super().async_shutdown()
