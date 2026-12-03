"""Time based position estimate of a cover.

Elero receivers only report end positions, the programmed positions and
"stopped in an undefined position", never a percentage. With the measured
travel times of a cover, the position is estimated from the time it moves.
The idea follows the TravelCalculator of xknx.
"""

from __future__ import annotations

POSITION_CLOSED = 0.0
POSITION_OPEN = 100.0

DIRECTION_STOPPED = 0
DIRECTION_UP = 1
DIRECTION_DOWN = -1


class TravelCalculator:
    """Estimate the position (0 = closed, 100 = open) from the travel time.

    Times are monotonic seconds passed in by the caller, so the calculator
    is easy to test.
    """

    def __init__(self, travel_time_up: float, travel_time_down: float) -> None:
        """Initialize with the full travel times in seconds (both > 0)."""
        self.travel_time_up = travel_time_up
        self.travel_time_down = travel_time_down
        self.direction = DIRECTION_STOPPED
        # Position when the movement started (or the known stopped position).
        self._position: float | None = None
        self._start_time = 0.0

    @property
    def is_traveling(self) -> bool:
        """Return True while the cover moves."""
        return self.direction != DIRECTION_STOPPED

    def set_position(self, position: float | None) -> None:
        """Set a known position (or unknown) and stop."""
        self.direction = DIRECTION_STOPPED
        self._position = position

    def position(self, now: float) -> float | None:
        """Return the estimated position at a time, None if unknown."""
        if self._position is None or not self.is_traveling:
            return self._position
        elapsed = max(0.0, now - self._start_time)
        if self.direction == DIRECTION_UP:
            moved = elapsed / self.travel_time_up * 100
            return min(POSITION_OPEN, self._position + moved)
        moved = elapsed / self.travel_time_down * 100
        return max(POSITION_CLOSED, self._position - moved)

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
        if target >= start:
            return (target - start) / 100 * self.travel_time_up
        return (start - target) / 100 * self.travel_time_down
