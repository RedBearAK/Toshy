__version__ = '20261227'

# remotekeys/session_guard.py
#
# May remote keys go to the virtual keyboard right now? That keyboard belongs to the machine, not
# to a session: with another session in front (a text console, another user, the login screen) its
# keys would be typed there. So: only while this user's desktop session is the active one on a
# seat, and not locked.
#
# The answer comes from systemd-logind and is kept up to date by its change signals. As long as it
# is not known, the answer is no, and the keys stay in the desktop's own stream.

from gi.repository import Gio, GLib


LOGIND_NAME         = 'org.freedesktop.login1'
SESSION_INTERFACE   = 'org.freedesktop.login1.Session'
PROPERTIES          = 'org.freedesktop.DBus.Properties'
# logind's own name for "the session of the caller, or the desktop session of the caller's user"
OWN_SESSION_PATH    = '/org/freedesktop/login1/session/auto'

ANSWER_LIMIT_MS     = 3000
RETRY_MS            = 5000


class SessionGuard:
    """Follows the session. 'changed' is called with no argument each time the answer changes."""

    def __init__(self, loop, changed, log):
        self._loop = loop
        self._changed = changed
        self._log = log
        self._bus = None
        self._open = False
        self._looking = False
        self._look_again = False
        self._problem = ''

    def may_type(self) -> 'bool':
        return self._open

    def start(self) -> 'None':
        """Begin to follow the session; returns at once."""
        Gio.bus_get(Gio.BusType.SYSTEM, None, self._connected)

    def _connected(self, _source, result) -> 'None':
        try:
            self._bus = Gio.bus_get_finish(result)
        except GLib.Error as problem:
            self._cannot_tell(problem.message)
            self._loop.later(RETRY_MS, self.start)
            return
        self._bus.set_exit_on_close(False)
        # Of any object: logind announces a new or another desktop session on the user's object,
        # and a switch or lock on the session's. They are few.
        self._bus.signal_subscribe(LOGIND_NAME, PROPERTIES, 'PropertiesChanged', None, None,
                                   Gio.DBusSignalFlags.NONE, self._something_changed)
        self._look()

    def _something_changed(self, _bus, _sender, _path, _interface_name, _signal, arguments) -> 'None':
        # Close at once when a session went away or was locked. If it was not this one, the answer
        # opens it again a moment later.
        changed = arguments.unpack()[1]
        if changed.get('Active') is False or changed.get('LockedHint') is True:
            self._set(False)
        self._look()

    def _look(self) -> 'None':
        """Ask logind for the session's state; one question at a time."""
        if self._looking:
            self._look_again = True
            return
        self._looking = True
        self._bus.call(LOGIND_NAME, OWN_SESSION_PATH, PROPERTIES, 'GetAll',
                       GLib.Variant('(s)', (SESSION_INTERFACE,)), GLib.VariantType.new('(a{sv})'),
                       Gio.DBusCallFlags.NONE, ANSWER_LIMIT_MS, None, self._answered)

    def _answered(self, bus, result) -> 'None':
        self._looking = False
        try:
            session = bus.call_finish(result).unpack()[0]
        except GLib.Error as problem:
            self._cannot_tell(problem.message)
            self._loop.later(RETRY_MS, self._look)
        else:
            self._problem = ''
            self._set(is_in_front(session))
        if self._look_again:
            self._look_again = False
            self._look()

    def _cannot_tell(self, problem: 'str') -> 'None':
        if problem != self._problem:
            self._problem = problem
            self._log(f"Remote keys stay with the desktop: no answer from logind about this session: "
                      f"'{problem}'")
        self._set(False)

    def _set(self, is_open: 'bool') -> 'None':
        if is_open != self._open:
            self._open = is_open
            self._changed()


def is_in_front(session: 'dict') -> 'bool':
    """Is a session with these logind properties the active one on a seat, and not locked?"""
    seat = session.get('Seat')
    has_seat = isinstance(seat, (tuple, list)) and len(seat) > 0 and bool(seat[0])
    return has_seat and session.get('Active') is True and session.get('LockedHint') is False

# End of file #
