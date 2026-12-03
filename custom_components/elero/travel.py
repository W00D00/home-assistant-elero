"""Time based position estimate of a cover.

Elero receivers only report end positions, the programmed positions and
"stopped in an undefined position", never a percentage. With the measured
travel times of a cover, the position is estimated from the time it moves.
The idea follows the TravelCalculator of xknx.

Roller shutters do not move evenly: the thick roll at the top moves the
curtain faster, and at the bottom the last seconds only close the gaps
between the slats. The midpoint (the position after half of the travel
time) bends the time-to-position line into two straight pieces.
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

    Inside, it counts the travel progress (the share of the full travel time
    from the bottom, 0-100); positions are mapped to and from it with the
    midpoint. Times are monotonic seconds passed in by the caller, so the
    calculator is easy to test.
    """

    def __init__(
        self,
        travel_time_up: float,
        travel_time_down: float,
        midpoint: float = DEFAULT_MIDPOINT,
    ) -> None:
        """Initialize with the full travel times in seconds (both > 0).

        midpoint: the position (1-99) at half of the travel time.
        """
        self.travel_time_up = travel_time_up
        self.travel_time_down = travel_time_down
        self.midpoint = min(99.0, max(1.0, midpoint))
        self.direction = DIRECTION_STOPPED
        # Progress when the movement started (or the known stopped one).
        self._progress: float | None = None
        self._start_time = 0.0

    def _to_position(self, progress: float) -> float:
        if progress <= 50:
            return progress / 50 * self.midpoint
        return self.midpoint + (progress - 50) / 50 * (100 - self.midpoint)

    def _to_progress(self, position: float) -> float:
        position = min(POSITION_OPEN, max(POSITION_CLOSED, position))
        if position <= self.midpoint:
            return position / self.midpoint * 50
        return 50 + (position - self.midpoint) / (100 - self.midpoint) * 50

    @property
    def is_traveling(self) -> bool:
        """Return True while the cover moves."""
        return self.direction != DIRECTION_STOPPED

    def set_position(self, position: float | None) -> None:
        """Set a known position (or unknown) and stop."""
        self.direction = DIRECTION_STOPPED
        self._progress = None if position is None else self._to_progress(position)

    def _progress_at(self, now: float) -> float | None:
        if self._progress is None or not self.is_traveling:
            return self._progress
        elapsed = max(0.0, now - self._start_time)
        if self.direction == DIRECTION_UP:
            moved = elapsed / self.travel_time_up * 100
            return min(POSITION_OPEN, self._progress + moved)
        moved = elapsed / self.travel_time_down * 100
        return max(POSITION_CLOSED, self._progress - moved)

    def position(self, now: float) -> float | None:
        """Return the estimated position at a time, None if unknown."""
        progress = self._progress_at(now)
        return None if progress is None else self._to_position(progress)

    def start(self, direction: int, now: float) -> None:
        """Start moving up or down from the current position."""
        self._progress = self._progress_at(now)
        self._start_time = now
        self.direction = direction

    def stop(self, now: float) -> None:
        """Stop at the current position."""
        self._progress = self._progress_at(now)
        self.direction = DIRECTION_STOPPED

    def travel_time(self, start: float, target: float) -> float:
        """Return the seconds needed to move from one position to another."""
        start = self._to_progress(start)
        target = self._to_progress(target)
        if target >= start:
            return (target - start) / 100 * self.travel_time_up
        return (start - target) / 100 * self.travel_time_down
