#!/usr/bin/env python3
__version__ = '20261224'

# When a wait of the Toshy KWin D-Bus service is worth a line in the log: at a few points
# after it began, then at regular intervals, so that a long wait stays visible without
# filling the journal.

LONG_WAIT_POINTS_S  = (1.0, 10.0, 30.0, 60.0)   # a wait without a limit: lines at these
LONG_WAIT_EVERY_S   = 300.0                     # seconds, then at each multiple of this


class WaitLines:
    """The line points of one wait. 'clock' is a monotonic clock in seconds."""

    def __init__(self, clock, points: 'tuple' = LONG_WAIT_POINTS_S,
                    every_s: 'float' = LONG_WAIT_EVERY_S):
        self.clock          = clock
        self.points         = points
        self.every_s        = every_s
        self.began_at       = clock()
        self.next_point_s   = self.point_after(0.0)

    def point_after(self, elapsed: 'float') -> 'float':
        for point in self.points:
            if point > elapsed:
                return point
        return (int(elapsed // self.every_s) + 1) * self.every_s

    def elapsed(self) -> 'float':
        return max(0.0, self.clock() - self.began_at)

    def due(self) -> 'bool':
        """True once for each line point that has passed (several passed at once count as
        one, after a suspend for example)"""
        elapsed = self.elapsed()
        if elapsed < self.next_point_s:
            return False
        self.next_point_s = self.point_after(elapsed)
        return True

# End of file #
