__version__ = '20261227'

# remotekeys/event_loop.py
#
# The few things the other parts need from a main loop: watch a socket, call something later,
# run and end. A thin layer over GLib's loop, which Gio's D-Bus code runs on, so that the relay
# and the keyboard need no GLib themselves.

from gi.repository import GLib

try:
    from gi.repository import GLibUnix
    _signal_add = GLibUnix.signal_add
except (ImportError, AttributeError):       # before GLib 2.80
    _signal_add = GLib.unix_signal_add


class EventLoop:
    """The program's main loop, and the exit status it ends with."""

    def __init__(self):
        self._loop = GLib.MainLoop()
        self._status = 0
        self._ended = False

    def run(self) -> 'int':
        """Run until end() is called; the exit status given there."""
        if not self._ended:
            self._loop.run()
        return self._status

    def end(self, status: 'int' = 0) -> 'None':
        """End run(). The first status other than 0 counts."""
        self._ended = True
        self._status = self._status or status
        self._loop.quit()

    @staticmethod
    def watch(fd: 'int', read: 'bool', write: 'bool', callback) -> 'int':
        """Call callback(readable, writable, gone) each time 'fd' is ready for what is asked, or
        its other end is gone, until unwatch() is called with the number returned here."""
        wanted = GLib.IOCondition.HUP | GLib.IOCondition.ERR
        if read:
            wanted |= GLib.IOCondition.IN
        if write:
            wanted |= GLib.IOCondition.OUT

        def ready(_fd, condition):
            callback(bool(condition & GLib.IOCondition.IN), bool(condition & GLib.IOCondition.OUT),
                     bool(condition & (GLib.IOCondition.HUP | GLib.IOCondition.ERR)))
            return True

        return GLib.io_add_watch(fd, GLib.PRIORITY_DEFAULT, wanted, ready)

    @staticmethod
    def later(delay_ms: 'int', callback) -> 'int':
        """Call callback() once, after 'delay_ms'. The number returned is for cancel(), up to the
        moment of the call."""
        def due():
            callback()
            return False

        return GLib.timeout_add(max(0, delay_ms), due)

    @staticmethod
    def every(delay_ms: 'int', callback) -> 'int':
        """Call callback() every 'delay_ms' for as long as the loop runs."""
        def due():
            callback()
            return True

        return GLib.timeout_add(max(1, delay_ms), due)

    @staticmethod
    def on_signal(number: 'int', callback) -> 'None':
        """Call callback() from the loop at each process signal 'number'."""
        def arrived():
            callback()
            return True

        _signal_add(GLib.PRIORITY_HIGH, number, arrived)

    @staticmethod
    def unwatch(watch: 'int') -> 'None':
        GLib.source_remove(watch)

    cancel = unwatch

# End of file #
