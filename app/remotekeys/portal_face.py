__version__ = '20261227'

# remotekeys/portal_face.py
#
# This program as the desktop portal sees it: a back end for remote control
# ('org.freedesktop.impl.portal.RemoteDesktop') that hands every call to the desktop's own back
# end and its answers back. The dialog that asks the user, the pointer, touch, clipboard and
# remembered permissions stay the desktop's. Two things are done here:
#
#   ConnectToEIS             the socket in the answer is replaced by one of ours, with a relay
#                            behind it that takes out the keys ('ei_relay.py')
#   NotifyKeyboardKeycode    the older way, one call for each key: the key is taken here
#
# Only the portal may call. It ties a session to the program that asked and to the user's answer;
# anyone else on the bus could type without being asked. And keys are taken only in a session that
# the user has allowed to use the keyboard.
#
# The session and request objects that the portal expects on a back end's own bus name exist here
# too, and pass on Close and Closed.

import time
import socket

from collections import deque
from gi.repository import Gio, GLib

from ei_relay import EiRelay
from portal_files import BackEnd, NotPossible


OWN_BUS_NAME        = 'org.freedesktop.impl.portal.desktop.remotekeys'
PORTAL_BUS_NAME     = 'org.freedesktop.portal.Desktop'
DESKTOP_PATH        = '/org/freedesktop/portal/desktop'
REMOTE_INTERFACE    = 'org.freedesktop.impl.portal.RemoteDesktop'
SESSION_INTERFACE   = 'org.freedesktop.impl.portal.Session'
REQUEST_INTERFACE   = 'org.freedesktop.impl.portal.Request'
PROPERTIES          = 'org.freedesktop.DBus.Properties'
ACCESS_DENIED       = 'org.freedesktop.DBus.Error.AccessDenied'

KEYBOARD_ALLOWED    = 1             # bit in the 'devices' that the answer to Start names

# The answers of a back end that runs but is not ready: GNOME's and others offer remote control only
# once they have reached the compositor
NOT_THERE_YET       = ('org.freedesktop.DBus.Error.InvalidArgs', 'org.freedesktop.DBus.Error.UnknownInterface',
                       'org.freedesktop.DBus.Error.UnknownMethod', 'org.freedesktop.DBus.Error.UnknownObject')
ASK_AGAIN_SECS      = 0.1

ANSWER_LIMIT_MS     = 25000
NO_LIMIT            = GLib.MAXINT   # for the calls that show a dialog: the user takes their time

# The interface as the portal defines it, calls with their arguments and results. Not taken from
# the desktop's back end, as one of them describes its own results wrongly.
CALLS = {
    'CreateSession':                (['o', 'o', 's', 'a{sv}'], ['u', 'a{sv}']),
    'SelectDevices':                (['o', 'o', 's', 'a{sv}'], ['u', 'a{sv}']),
    'Start':                        (['o', 'o', 's', 's', 'a{sv}'], ['u', 'a{sv}']),
    'NotifyPointerMotion':          (['o', 'a{sv}', 'd', 'd'], []),
    'NotifyPointerMotionAbsolute':  (['o', 'a{sv}', 'u', 'd', 'd'], []),
    'NotifyPointerButton':          (['o', 'a{sv}', 'i', 'u'], []),
    'NotifyPointerAxis':            (['o', 'a{sv}', 'd', 'd'], []),
    'NotifyPointerAxisDiscrete':    (['o', 'a{sv}', 'u', 'i'], []),
    'NotifyKeyboardKeycode':        (['o', 'a{sv}', 'i', 'u'], []),
    'NotifyKeyboardKeysym':         (['o', 'a{sv}', 'i', 'u'], []),
    'NotifyTouchDown':              (['o', 'a{sv}', 'u', 'u', 'd', 'd'], []),
    'NotifyTouchMotion':            (['o', 'a{sv}', 'u', 'u', 'd', 'd'], []),
    'NotifyTouchUp':                (['o', 'a{sv}', 'u'], []),
    'ConnectToEIS':                 (['o', 's', 'a{sv}'], ['h']),
}
CALLS_WITH_REQUEST  = ('CreateSession', 'SelectDevices', 'Start')
# Clicks, scrolls and characters go with the modifiers before them, which take a longer way: such a
# call waits until they have settled, and the calls behind it wait with it (see 'virtual_keyboard.py')
CALLS_WITH_MODIFIERS = ('NotifyPointerButton', 'NotifyPointerAxis', 'NotifyPointerAxisDiscrete',
                        'NotifyKeyboardKeysym')
REMOTE_PROPERTIES   = ('AvailableDeviceTypes', 'version')


def _interface(xml: 'str') -> 'Gio.DBusInterfaceInfo':
    return Gio.DBusNodeInfo.new_for_xml(f'<node>{xml}</node>').interfaces[0]


def _remote_interface() -> 'Gio.DBusInterfaceInfo':
    def arguments(kinds, direction):
        return ''.join(f'<arg type="{kind}" direction="{direction}"/>' for kind in kinds)
    methods = ''.join(f'<method name="{name}">{arguments(given, "in")}{arguments(back, "out")}</method>'
                      for name, (given, back) in CALLS.items())
    properties = ''.join(f'<property name="{name}" type="u" access="read"/>' for name in REMOTE_PROPERTIES)
    return _interface(f'<interface name="{REMOTE_INTERFACE}">{methods}{properties}</interface>')


def _closable_interface(name: 'str') -> 'Gio.DBusInterfaceInfo':
    return _interface(f'<interface name="{name}"><method name="Close"/><signal name="Closed"/>'
                      '<property name="version" type="u" access="read"/></interface>')


def ask_remote_properties(bus, back_end: 'BackEnd', limit_ms: 'int') -> 'dict[str, int]':
    """The properties of remote control at the desktop's back end, which the bus starts for this
    if need be (the portal would do the same a moment later). Asks again until the back end offers
    remote control or 'limit_ms' is over; raises GLib.Error then, and NotPossible when the back end
    has no remote control."""
    ends_at = time.monotonic() + limit_ms / 1000
    while True:
        left_ms = max(1, int((ends_at - time.monotonic()) * 1000))
        try:
            answer = bus.call_sync(back_end.bus_name, DESKTOP_PATH, PROPERTIES, 'GetAll',
                                   GLib.Variant('(s)', (REMOTE_INTERFACE,)), GLib.VariantType.new('(a{sv})'),
                                   Gio.DBusCallFlags.NONE, left_ms, None).unpack()[0]
            properties = _known_properties(answer)
            if 'version' not in properties:
                raise NotPossible(f"the desktop's back end '{back_end.name}' has no remote control")
            return properties
        except GLib.Error as problem:
            if (Gio.DBusError.get_remote_error(problem) not in NOT_THERE_YET
                    or time.monotonic() + ASK_AGAIN_SECS >= ends_at):
                raise
        time.sleep(ASK_AGAIN_SECS)


def _known_properties(values: 'dict') -> 'dict[str, int]':
    return {name: value for name, value in values.items()
            if name in REMOTE_PROPERTIES and isinstance(value, int) and 0 <= value < 1 << 32}


class RemoteSession:
    """One approved, or still to be approved, remote control session of a program."""

    def __init__(self, path: 'str', keys):
        self.path = path
        self.keys = keys                # its ProgramKeys, whichever way they come
        self.started = False            # the user has said yes
        self.may_use_keyboard = False
        self.relays = []
        self.waiting_calls = deque()    # and when each came; behind one that waits for its modifier
        self.waiting_timer = None
        self.closed_signal = 0


class PortalFace:
    """The back end on the bus. 'keyboard' is the VirtualKeyboard, 'folder' the RuntimeFolder;
    'changed' is called with no argument when attached() or programs() may have changed."""

    def __init__(self, loop, bus, back_end_name: 'str', properties: 'dict', keyboard, folder, changed, log):
        self._loop = loop
        self._bus = bus
        self._back_end = back_end_name
        self._properties = properties
        self._keyboard = keyboard
        self._folder = folder
        self._changed = changed
        self._log = log
        self._sessions = {}
        self._registered = {}           # path of a session or request -> its number on the bus
        self._portal = ''               # the portal's unique name on the bus
        self._property_readers = deque(maxlen=16)
        self._attached = False

        bus.register_object(DESKTOP_PATH, _remote_interface(), self._called, self._property, None)
        Gio.bus_watch_name_on_connection(bus, PORTAL_BUS_NAME, Gio.BusNameWatcherFlags.NONE,
                                         self._portal_appeared, self._portal_vanished)
        Gio.bus_watch_name_on_connection(bus, back_end_name, Gio.BusNameWatcherFlags.NONE,
                                         None, self._back_end_vanished)

    # --- What the outside may ask

    def attached(self) -> 'bool':
        """Does the portal that runs now use this program?"""
        return self._attached

    def programs(self) -> 'int':
        """How many sessions the user has allowed that are still open."""
        return sum(session.started for session in self._sessions.values())

    def end_all(self) -> 'None':
        """End every session, on both sides, before this program ends."""
        for session in list(self._sessions.values()):
            self._end_session(session, tell_portal=True, tell_back_end=True)
        self._bus.flush_sync(None)

    # --- The portal and the desktop's back end come and go

    def _portal_appeared(self, _bus, _name, owner: 'str') -> 'None':
        self._portal = owner
        self._set_attached(owner in self._property_readers)

    def _portal_vanished(self, _bus, _name) -> 'None':
        self._portal = ''
        for session in list(self._sessions.values()):
            self._end_session(session, tell_portal=False, tell_back_end=True)
        self._set_attached(False)

    def _back_end_vanished(self, _bus, _name) -> 'None':
        for session in list(self._sessions.values()):
            self._end_session(session, tell_portal=True, tell_back_end=False)

    def _set_attached(self, attached: 'bool') -> 'None':
        self._attached = attached
        self._folder.mark_attached(attached)
        self._changed()

    def _property(self, _bus, sender: 'str', _path, _interface_name, name: 'str') -> 'GLib.Variant':
        # The portal reads these when it starts with our back end in its settings, before it has
        # its name on the bus, so the readers are remembered until then.
        if sender not in self._property_readers:
            self._property_readers.append(sender)
        if sender == self._portal and not self._attached:
            self._set_attached(True)
        return GLib.Variant('u', self._properties.get(name, 0))

    # --- Calls

    def _refused(self, sender: 'str', what: 'str', invocation) -> 'bool':
        if self._portal and sender == self._portal:
            return False
        self._log(f"Refused '{what}' from '{sender}', which is not the desktop portal.")
        invocation.return_dbus_error(ACCESS_DENIED, 'Only the desktop portal may call this.')
        return True

    def _called(self, _bus, sender, _path, _interface_name, method, arguments, invocation) -> 'None':
        if self._refused(sender, method, invocation):
            return
        if method in CALLS_WITH_REQUEST:
            self._call_with_request(method, arguments, invocation)
            return
        session = self._sessions.get(arguments.get_child_value(0).get_string())
        if method == 'ConnectToEIS':
            self._connect(session, arguments, invocation)
        elif session is None:
            self._pass_on(method, arguments, invocation)
        else:
            session.waiting_calls.append((time.monotonic(), method, arguments, invocation))
            if session.waiting_timer is None:
                self._work_off(session)

    def _call_with_request(self, method, arguments, invocation) -> 'None':
        """A call that may show a dialog, which the portal can close through the request object."""
        request_path, session_path = (arguments.get_child_value(index).get_string() for index in (0, 1))
        if method == 'CreateSession' and session_path not in self._sessions:
            self._add_session(session_path)
        self._register(request_path, REQUEST_INTERFACE)

        def done(answer, _fds):
            self._unregister(request_path)
            session = self._sessions.get(session_path)
            if session is None:
                return
            response, results = answer.unpack() if answer is not None else (2, {})
            if method == 'Start' and response == 0:
                session.started = True
                devices = results.get('devices')
                session.may_use_keyboard = isinstance(devices, int) and bool(devices & KEYBOARD_ALLOWED)
                self._changed()
            elif method == 'CreateSession' and response != 0:
                self._end_session(session, tell_portal=False, tell_back_end=False)

        self._pass_on(method, arguments, invocation, limit_ms=NO_LIMIT, done=done)

    def _connect(self, session: 'RemoteSession | None', arguments, invocation) -> 'None':
        if session is None or not session.started:
            invocation.return_dbus_error(ACCESS_DENIED, 'The user has not approved this session.')
            return
        self._pass_on('ConnectToEIS', arguments, invocation,
                      change=lambda answer, fds: self._with_relay(session, answer, fds))

    def _with_relay(self, session: 'RemoteSession', answer, fds):
        """The answer to ConnectToEIS with our socket in it. When that cannot be made, the
        desktop's own goes through: remote control works then, without the keymapper."""
        if not session.may_use_keyboard or self._sessions.get(session.path) is not session:
            return answer, fds
        opened = []
        try:
            compositor = socket.socket(fileno=fds.get(answer.unpack()[0]))
            opened.append(compositor)
            if compositor.family != socket.AF_UNIX or compositor.type != socket.SOCK_STREAM:
                raise OSError('not a stream socket')
            program, handed_out = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
            opened += [program, handed_out]
            handed_out.setblocking(False)       # as libei expects; it reads until nothing is left
            own_fds = Gio.UnixFDList.new()
            own_answer = GLib.Variant('(h)', (own_fds.append(handed_out.fileno()),))
        except (OSError, GLib.Error, AttributeError, TypeError, ValueError) as problem:
            self._log(f"The desktop's own connection goes through, its keys with it: '{problem}'")
            for sock in opened:
                sock.close()
            return answer, fds
        handed_out.close()          # the list has a copy
        session.relays.append(EiRelay(self._loop, program, compositor, session.keys,
                                      session.relays.remove, self._log))
        return own_answer, own_fds

    def _work_off(self, session: 'RemoteSession') -> 'None':
        """Take the calls of a session that has begun, in their order, up to one that has to wait
        for its modifier."""
        while session.waiting_calls:
            came_at, method, arguments, invocation = session.waiting_calls[0]
            if method in CALLS_WITH_MODIFIERS:
                wait_ms = session.keys.wait_ms(came_at)
                if wait_ms > 0:
                    session.waiting_timer = self._loop.later(wait_ms, lambda: self._waited(session))
                    return
            session.waiting_calls.popleft()
            if method == 'NotifyKeyboardKeycode' and self._took_key(session, arguments):
                invocation.return_value(None)
            else:
                self._pass_on(method, arguments, invocation)

    def _waited(self, session: 'RemoteSession') -> 'None':
        session.waiting_timer = None
        self._work_off(session)

    @staticmethod
    def _took_key(session: 'RemoteSession', arguments) -> 'bool':
        code, state = (arguments.get_child_value(index).unpack() for index in (2, 3))
        return session.started and session.may_use_keyboard and state in (0, 1) \
            and session.keys.take(code, bool(state))

    def _pass_on(self, method, arguments, invocation, path=DESKTOP_PATH, interface=REMOTE_INTERFACE,
                 limit_ms=ANSWER_LIMIT_MS, change=None, done=None) -> 'None':
        """Call the desktop's back end and hand its answer to the caller. change(answer, fds) may
        put another answer in its place; done(answer or None, fds) hears of it first. An answer of
        another type than the portal defines counts as an error."""
        reply_type = GLib.VariantType.new(f'({"".join(CALLS[method][1])})') if method in CALLS else None
        def answered(bus, result):
            answer, fds, problem = None, None, None
            try:
                answer, fds = bus.call_with_unix_fd_list_finish(result)
            except GLib.Error as error:
                problem = error
            if done is not None:
                done(answer, fds)
            if problem is not None:
                name = Gio.DBusError.get_remote_error(problem) or 'org.freedesktop.DBus.Error.Failed'
                Gio.DBusError.strip_remote_error(problem)
                invocation.return_dbus_error(name, problem.message)
                return
            if change is not None:
                answer, fds = change(answer, fds)
            invocation.return_value_with_unix_fd_list(answer, fds)

        self._bus.call_with_unix_fd_list(self._back_end, path, interface, method, arguments, reply_type,
                                         Gio.DBusCallFlags.NONE, limit_ms, None, None, answered)

    # --- Session and request objects

    def _add_session(self, path: 'str') -> 'None':
        session = RemoteSession(path, self._keyboard.new_program())
        self._sessions[path] = session
        self._register(path, SESSION_INTERFACE)
        session.closed_signal = self._bus.signal_subscribe(
            self._back_end, SESSION_INTERFACE, 'Closed', path, None, Gio.DBusSignalFlags.NONE,
            lambda *_: self._end_session(session, tell_portal=True, tell_back_end=False))
        self._folder.save_sessions(self._back_end, self._sessions)

    def _end_session(self, session: 'RemoteSession', tell_portal: 'bool', tell_back_end: 'bool') -> 'None':
        if self._sessions.get(session.path) is not session:
            return
        del self._sessions[session.path]
        self._bus.signal_unsubscribe(session.closed_signal)
        if session.waiting_timer is not None:
            self._loop.cancel(session.waiting_timer)
            session.waiting_timer = None
        for _came_at, _method, _arguments, invocation in session.waiting_calls:
            invocation.return_dbus_error(ACCESS_DENIED, 'The session has ended.')
        session.waiting_calls.clear()
        self._keyboard.forget_program(session.keys)
        for relay in list(session.relays):
            relay.close()
        if tell_portal:
            self._bus.emit_signal(None, session.path, SESSION_INTERFACE, 'Closed', None)
        if tell_back_end:
            self._bus.call(self._back_end, session.path, SESSION_INTERFACE, 'Close', None, None,
                           Gio.DBusCallFlags.NO_AUTO_START, ANSWER_LIMIT_MS, None, None)
        self._unregister(session.path)
        self._folder.save_sessions(self._back_end, self._sessions)
        self._changed()

    def _register(self, path: 'str', interface: 'str') -> 'None':
        def closed(_bus, sender, _path, _interface_name, method, arguments, invocation):
            if self._refused(sender, f'{interface}.{method}', invocation):
                return
            self._pass_on(method, arguments, invocation, path=path, interface=interface)
            session = self._sessions.get(path)
            if interface == SESSION_INTERFACE and session is not None:
                self._end_session(session, tell_portal=False, tell_back_end=False)

        if path not in self._registered:
            self._registered[path] = self._bus.register_object(
                path, _closable_interface(interface), closed, lambda *_: GLib.Variant('u', 1), None)

    def _unregister(self, path: 'str') -> 'None':
        number = self._registered.pop(path, None)
        if number is not None:
            self._bus.unregister_object(number)

# End of file #
