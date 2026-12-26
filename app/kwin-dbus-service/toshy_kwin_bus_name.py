#!/usr/bin/env python3
__version__ = '20261225'

# The Toshy KWin D-Bus service asks for its bus name here. While an earlier instance still owns
# the name, this one waits in the bus's queue and serves nothing; the earlier one is not killed
# and serves the window context until it ends. The KWin script is loaded only once the name is
# ours, because its reports go to the name.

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
    connection owns it. 'log(level, text)' takes the lines, 'clock' is a monotonic clock.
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
        False (after a line) for any other answer. The receiver is added first, so that an
        acquisition right after the request is not missed."""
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
        """'NameAcquired', which the bus also sends for this connection's unique name"""
        if str(acquired_name) == self.name:
            self.became_owner()

    def became_owner(self) -> None:
        if self.owned:      # the signal also follows an immediate ownership
            return
        self.owned = True
        if self.queue_lines is not None:
            self.log('--', f"This instance owns the bus name '{self.name}' after "
                            f"{self.queue_lines.elapsed():.1f} s and serves it now")
        self.on_owned()

    def queue_tick(self) -> 'bool':
        """The timer while queued. True keeps it."""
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
