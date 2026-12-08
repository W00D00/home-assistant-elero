"""Time based position estimate of a cover.

Elero receivers only report end positions, the programmed positions and
"stopped in an undefined position", never a percentage. With the measured
travel times of a cover, the position is estimated from the time it moves.
The idea follows the TravelCalculator of xknx.

Roller shutters do not move evenly: the thick roll at the top moves the
curtain faster, and at the bottom the last seconds only close the gaps
between the slats. The midpoint (the position after half of the travel
time) bends the time-to-position line into two straight pieces. It can
differ between up and down (e.g. the slat gaps open first on the way up).
"""

from __future__ import annotations

POSITION_CLOSED = 0.0
POSITION_OPEN = 100.0
DEFAULT_MIDPOINT = 50.0

DIRECTION_STOPPED = 0
DIRECTION_UP = 1
DIRECTION_DOWN = -1


class TravelCalculator:
    """Estimate the position (0 = closed, 100 = open) from the travel time.

    Inside, a position is mapped to the travel progress (the share of the
    full travel time from the bottom, 0-100) with the midpoint of the
    direction of travel, moved on by the time, and mapped back. Times are
    monotonic seconds passed in by the caller, so the calculator is easy to
    test.
    """

    def __init__(
        self,
        travel_time_up: float,
        travel_time_down: float,
        midpoint: float = DEFAULT_MIDPOINT,
        midpoint_up: float | None = None,
    ) -> None:
        """Initialize with the full travel times in seconds (both > 0).

        midpoint: the position (1-99) at half of the travel time.
        midpoint_up: the same on the way up, if it differs (then midpoint
        is the one on the way down).
        """
        self.travel_time_up = travel_time_up
        self.travel_time_down = travel_time_down
        self.midpoint = midpoint
        self.midpoint_up = midpoint_up
        self.direction = DIRECTION_STOPPED
        # Position when the movement started (or the known stopped one).
        self._position: float | None = None
        self._start_time = 0.0

    @property
    def midpoint(self) -> float:
        """Return the position at half of the travel time (down)."""
        return self._midpoint

    @midpoint.setter
    def midpoint(self, value: float) -> None:
        self._midpoint = min(99.0, max(1.0, value))

    @property
    def midpoint_up(self) -> float | None:
        """Return the position at half of the travel time up, if it differs."""
        return self._midpoint_up

    @midpoint_up.setter
    def midpoint_up(self, value: float | None) -> None:
        self._midpoint_up = None if not value else min(99.0, max(1.0, value))

    def _midpoint_of(self, direction: int) -> float:
        if direction == DIRECTION_UP and self._midpoint_up is not None:
            return self._midpoint_up
        return self._midpoint

    def _to_position(self, progress: float, direction: int) -> float:
        midpoint = self._midpoint_of(direction)
        if progress <= 50:
            return progress / 50 * midpoint
        return midpoint + (progress - 50) / 50 * (100 - midpoint)

    def _to_progress(self, position: float, direction: int) -> float:
        midpoint = self._midpoint_of(direction)
        position = min(POSITION_OPEN, max(POSITION_CLOSED, position))
        if position <= midpoint:
            return position / midpoint * 50
        return 50 + (position - midpoint) / (100 - midpoint) * 50

    @property
    def is_traveling(self) -> bool:
        """Return True while the cover moves."""
        return self.direction != DIRECTION_STOPPED

    def set_position(self, position: float | None) -> None:
        """Set a known position (or unknown) and stop."""
        self.direction = DIRECTION_STOPPED
        self._position = (
            None
            if position is None
            else min(POSITION_OPEN, max(POSITION_CLOSED, position))
        )

    def position(self, now: float) -> float | None:
        """Return the estimated position at a time, None if unknown."""
        if self._position is None or not self.is_traveling:
            return self._position
        elapsed = max(0.0, now - self._start_time)
        progress = self._to_progress(self._position, self.direction)
        if self.direction == DIRECTION_UP:
            progress = min(
                POSITION_OPEN, progress + elapsed / self.travel_time_up * 100
            )
        else:
            progress = max(
                POSITION_CLOSED, progress - elapsed / self.travel_time_down * 100
            )
        return self._to_position(progress, self.direction)

    def start(self, direction: int, now: float) -> None:
        """Start moving up or down from the current position."""
        self._position = self.position(now)
        self._start_time = now
        self.direction = direction

    def stop(self, now: float) -> None:
        """Stop at the current position."""
        self._position = self.position(now)
        self.direction = DIRECTION_STOPPED

    def travel_time(self, start: float, target: float) -> float:
        """Return the seconds needed to move from one position to another."""
        direction = DIRECTION_UP if target >= start else DIRECTION_DOWN
        start = self._to_progress(start, direction)
        target = self._to_progress(target, direction)
        if direction == DIRECTION_UP:
            return (target - start) / 100 * self.travel_time_up
        return (start - target) / 100 * self.travel_time_down
