#!/usr/bin/env python3
__version__ = '20261224'

# The Toshy KWin D-Bus service asks for its bus name here, with queueing allowed (no flags).
# While an earlier instance still owns the name (stopped by the launcher and not gone yet, or
# one that ignores its stop signal), this instance waits in the bus's queue and serves
# nothing; the bus sends it 'NameAcquired' when the earlier owner's connection closes. Work
# that needs the name (loading the KWin script, whose reports go to the name) starts only
# then. Nothing is killed: the earlier owner serves the window context until it ends.

from toshy_kwin_wait_lines import WaitLines

# Replies of RequestName (D-Bus specification)
REQUEST_NAME_REPLY_PRIMARY_OWNER    = 1
REQUEST_NAME_REPLY_IN_QUEUE         = 2
REQUEST_NAME_REPLY_EXISTS           = 3
REQUEST_NAME_REPLY_ALREADY_OWNER    = 4

BUS_DAEMON_NAME     = 'org.freedesktop.DBus'
BUS_DAEMON_PATH     = '/org/freedesktop/DBus'
BUS_DAEMON_IFACE    = 'org.freedesktop.DBus'


class BusNameOwner:
    """
    Ask for 'name' on 'bus' (a dbus-python bus) and call 'on_owned' once, when this
    connection owns the name: at once when RequestName answers that, else on the bus's
    'NameAcquired' for the name. 'log(level, text)' takes the lines, 'clock' is a monotonic
    clock in seconds.
    """

    def __init__(self, bus, name: 'str', on_owned, log, clock):
        self.bus            = bus
        self.name           = name
        self.on_owned       = on_owned
        self.log            = log
        self.clock          = clock
        self.owned          = False
        self.queue_lines    = None      # set while waiting in the queue

    def request(self) -> 'bool':
        """Ask for the name. True when this connection owns it or waits in the queue for it;
        False (after a line) for any other answer. The 'NameAcquired' receiver is added
        first, so an acquisition right after the request is not missed; the bus also sends
        the signal after an immediate ownership, which became_owner() ignores."""
        self.bus.add_signal_receiver(self.on_name_acquired, signal_name='NameAcquired',
                                        dbus_interface=BUS_DAEMON_IFACE,
                                        bus_name=BUS_DAEMON_NAME, path=BUS_DAEMON_PATH)
        reply = self.bus.request_name(self.name, 0)
        if reply in (REQUEST_NAME_REPLY_PRIMARY_OWNER, REQUEST_NAME_REPLY_ALREADY_OWNER):
            self.became_owner()
            return True
        if reply == REQUEST_NAME_REPLY_IN_QUEUE:
            self.queue_lines = WaitLines(self.clock)
            return True
        self.log('EE', f"The bus answered {reply!a} to the request for the name "
                        f"'{self.name}'; this instance cannot serve it")
        return False

    def on_name_acquired(self, acquired_name) -> None:
        """The bus's 'NameAcquired' signal (also sent for this connection's unique name)"""
        if str(acquired_name) == self.name:
            self.became_owner()

    def became_owner(self) -> None:
        if self.owned:
            return
        self.owned = True
        if self.queue_lines is not None:
            self.log('--', f"This instance owns the bus name '{self.name}' after "
                            f"{self.queue_lines.elapsed():.1f} s and serves it now")
        self.on_owned()

    def queue_tick(self) -> 'bool':
        """The timer while queued: a line at each due point. True keeps the timer."""
        if self.owned or self.queue_lines is None:
            return False
        if self.queue_lines.due():
            self.log('WW', f"Waiting for the bus name '{self.name}', which another process "
                            "still owns: an earlier instance of this service that has not "
                            "ended? This instance serves nothing until the bus gives it the "
                            "name, when that process ends "
                            f"({self.queue_lines.elapsed():.0f} s so far)")
        return True

# End of file #
