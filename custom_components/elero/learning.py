"""Learning the travel times of a cover from its normal use.

Elero receivers report only end positions, and only when asked. A full run
from one end position to the other, started by Home Assistant, is still a
measurement of the travel time: the start is the moment the stick sent the
command, and the arrival lies between the last poll that reported "moving"
and the first poll that reported the other end position. The middle of
that window is taken as the arrival.

Some motors back off a little right after reaching the top end position
to relieve the curtain: they report moving the other way for a moment and
then the end position. That answer marks the arrival as well.

A run counts only if it started in a confirmed end position and nothing
interrupted it: no other command, no stop, no programmed position, no error.
Runs started by a remote are never measured, as their start is unknown.

The learned travel time of a direction is the median of its last good
measurements, so one bad run cannot spoil it, and a motor that runs slower
in the cold is followed.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from statistics import median
from typing import Any

from .transmitter import (
    INFO_BOTTOM_POS_STOP_WICH_INT_POS,
    INFO_BOTTOM_POSITION_STOP,
    INFO_MOVING_DOWN,
    INFO_MOVING_UP,
    INFO_START_TO_MOVE_DOWN,
    INFO_START_TO_MOVE_UP,
    INFO_TOP_POS_STOP_WICH_TILT_POS,
    INFO_TOP_POSITION_STOP,
)
from .travel import DIRECTION_DOWN, DIRECTION_UP

TOP_STATES = frozenset({INFO_TOP_POSITION_STOP, INFO_TOP_POS_STOP_WICH_TILT_POS})
BOTTOM_STATES = frozenset(
    {INFO_BOTTOM_POSITION_STOP, INFO_BOTTOM_POS_STOP_WICH_INT_POS}
)
MOVING = {
    INFO_START_TO_MOVE_UP: DIRECTION_UP,
    INFO_MOVING_UP: DIRECTION_UP,
    INFO_START_TO_MOVE_DOWN: DIRECTION_DOWN,
    INFO_MOVING_DOWN: DIRECTION_DOWN,
}
DIRECTION_NAMES = {DIRECTION_UP: "up", DIRECTION_DOWN: "down"}

# Good measurements kept per direction; the median of them is learned.
SAMPLES = 5
# The arrival must be known this well (seconds between the last "moving"
# and the first end position answer). The normal fast poll gives about 2 s.
MAX_WINDOW = 3.0
# Plausible travel times (seconds).
MIN_TIME = 1.0
MAX_TIME = 300.0
# A measurement further than this from the learned time is dropped.
MAX_DEVIATION = 0.15
# Discarded measurements kept for the diagnostics.
DISCARDS = 5


@dataclass
class _Run:
    direction: int
    start: float
    last_moving: float | None = None
    # First answer of moving back from the end position (relief).
    backing_off: float | None = None


class TravelLearner:
    """Measure full runs of one cover and learn its travel times.

    Times are monotonic seconds passed in by the caller, so the learner is
    easy to test.
    """

    def __init__(
        self,
        samples_up: list[float] | None = None,
        samples_down: list[float] | None = None,
    ) -> None:
        """Initialize with the saved measurements, if any."""
        self._rest_status: str | None = None
        self._run: _Run | None = None
        self.samples: dict[int, deque[float]] = {
            DIRECTION_UP: deque(samples_up or (), maxlen=SAMPLES),
            DIRECTION_DOWN: deque(samples_down or (), maxlen=SAMPLES),
        }
        self.discarded: deque[dict[str, Any]] = deque(maxlen=DISCARDS)

    @property
    def measuring(self) -> int | None:
        """Return the direction measured now, None if no run is measured."""
        return None if self._run is None else self._run.direction

    def elapsed(self, now: float) -> float | None:
        """Return the seconds since the measured run started."""
        return None if self._run is None else now - self._run.start

    def learned(self, direction: int) -> float | None:
        """Return the learned travel time of a direction (seconds)."""
        samples = self.samples[direction]
        return round(median(samples), 1) if samples else None

    def _discard(self, reason: str, now: float) -> None:
        run = self._run
        self._run = None
        if run is None:
            return
        self.discarded.append(
            {
                "direction": DIRECTION_NAMES[run.direction],
                "after_seconds": round(now - run.start, 1),
                "reason": reason,
            }
        )

    def command(self, direction: int | None, now: float) -> None:
        """Follow a command the stick has sent.

        direction: up or down for UP and DOWN, None for any other command.
        """
        if self._run is not None:
            self._discard("another command", now)
        if direction == DIRECTION_DOWN and self._rest_status in TOP_STATES:
            self._run = _Run(DIRECTION_DOWN, now)
        elif direction == DIRECTION_UP and self._rest_status in BOTTOM_STATES:
            self._run = _Run(DIRECTION_UP, now)

    def response(self, status: str | None, now: float) -> float | None:
        """Follow an answer of the receiver.

        Returns the measured travel time when a run is complete and good.
        """
        moving = MOVING.get(status) if status else None
        if moving is None:
            self._rest_status = status
        run = self._run
        if run is None:
            return None
        if moving is not None:
            if moving == run.direction and run.backing_off is None:
                run.last_moving = now
            elif moving != run.direction and run.last_moving is not None:
                # Arrived and backing off; the end position follows.
                if run.backing_off is None:
                    run.backing_off = now
            else:
                self._discard("moved the other way", now)
            return None
        end = TOP_STATES if run.direction == DIRECTION_UP else BOTTOM_STATES
        if status not in end:
            # Stopped, a programmed position, the start position, an error.
            self._discard(f"answer '{status}'", now)
            return None
        if run.last_moving is None:
            self._discard("no moving answer before the end position", now)
            return None
        arrived = now if run.backing_off is None else run.backing_off
        window = arrived - run.last_moving
        if window > MAX_WINDOW:
            self._discard(f"arrival unclear ({window:.1f} s)", now)
            return None
        measured = (run.last_moving + arrived) / 2 - run.start
        if not MIN_TIME <= measured <= MAX_TIME:
            self._discard(f"implausible {measured:.1f} s", now)
            return None
        learned = self.learned(run.direction)
        if learned and abs(measured - learned) > learned * MAX_DEVIATION:
            self._discard(f"{measured:.1f} s too far from {learned} s", now)
            return None
        self._run = None
        self.samples[run.direction].append(measured)
        return measured

    def as_dict(self) -> dict[str, Any]:
        """Return the state for the diagnostics."""
        return {
            "measuring": DIRECTION_NAMES.get(self.measuring)
            if self.measuring
            else None,
            "learned_up": self.learned(DIRECTION_UP),
            "learned_down": self.learned(DIRECTION_DOWN),
            "samples_up": [round(s, 2) for s in self.samples[DIRECTION_UP]],
            "samples_down": [round(s, 2) for s in self.samples[DIRECTION_DOWN]],
            "discarded": list(self.discarded),
        }
