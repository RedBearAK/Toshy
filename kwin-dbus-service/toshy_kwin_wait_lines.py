#!/usr/bin/env python3
__version__ = '20261225'

# When a wait of the Toshy KWin D-Bus service or of its fallback setup gets a line in the log:
# often at first, then rarely, so that a long wait stays visible without filling the journal.

LINE_POINTS_S   = (1.0, 10.0, 30.0, 60.0)   # lines at these seconds of a wait,
LINE_EVERY_S    = 300.0                     # then at each multiple of this


class WaitLines:
    """The lines of one wait, which begins now. 'clock' is a monotonic clock in seconds."""

    def __init__(self, clock):
        self.clock          = clock
        self.began_at       = clock()
        self.next_point_s   = self.point_after(0.0)

    @staticmethod
    def point_after(elapsed: 'float') -> 'float':
        for point in LINE_POINTS_S:
            if point > elapsed:
                return point
        return (int(elapsed // LINE_EVERY_S) + 1) * LINE_EVERY_S

    def elapsed(self) -> 'float':
        return max(0.0, self.clock() - self.began_at)

    def due(self) -> 'bool':
        """True once for each point that has passed (several at once, as after a suspend,
        count as one)"""
        elapsed = self.elapsed()
        if elapsed < self.next_point_s:
            return False
        self.next_point_s = self.point_after(elapsed)
        return True

# End of file #
