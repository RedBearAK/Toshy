#!/usr/bin/env python3
__version__ = '20261227'

# remotekeys/remotekeys.py
#
# Lets a keymapper see the keys of remote control programs (screen and keyboard sharing, remote
# desktops) on Wayland. Such keys go from the program straight into the compositor, past every
# keyboard device, so a keymapper that reads devices never sees them. This program stands between
# the desktop portal and the desktop's own back end for remote control and puts the keys on a
# virtual keyboard instead; everything else passes through.
#
#   event_loop.py           the main loop
#   ei_messages.py          the protocol on the socket, as far as needed
#   virtual_keyboard.py     the keyboard, and who holds which key
#   session_guard.py        is this session in front and not locked?
#   ei_relay.py             one program's connection
#   portal_files.py         the portal's settings files
#   portal_face.py          the back end that the portal calls
#
# It is meant to run as a systemd user service (Type=notify) that is ordered before the portal,
# and it takes no arguments. The state is shown in the service's status text. It ends with
#   0   when it was told to stop
#   1   when it cannot work here (the status text says why), or after a problem
#   2   when it was started by root or with arguments
#
# Needs Python 3.8, PyGObject (Gio, GLib) and evdev. No key and no text is ever logged.

import os
import sys
import signal
import socket
import traceback

# Started by path, also with 'python3 -I', which leaves out the program's own folder
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from gi.repository import Gio, GLib                                     # noqa: E402

from event_loop import EventLoop                                        # noqa: E402
from portal_face import OWN_BUS_NAME, PortalFace, ask_remote_properties  # noqa: E402
from portal_files import NotPossible, PortalSettings, RuntimeFolder     # noqa: E402
from session_guard import SessionGuard                                  # noqa: E402
from virtual_keyboard import UinputDevice, VirtualKeyboard              # noqa: E402


# The portal, and every program that waits for it, waits for this start. A desktop that is slow to
# come up needs more than 5 s; the service's own limit ('TimeoutStartSec=') is 12 s.
BACK_END_LIMIT_MS   = 8000

NAME_OWNED          = 1             # the bus's answer: the name is ours now
NAME_DO_NOT_QUEUE   = 4


def log(text: 'str') -> 'None':
    print(text, file=sys.stderr, flush=True)


def tell_systemd(**values) -> 'None':
    """sd_notify(3) in a few lines; does nothing when systemd did not start this program."""
    address = os.environ.get('NOTIFY_SOCKET', '')
    if address[:1] not in ('/', '@'):
        return
    if address.startswith('@'):
        address = '\0' + address[1:]
    message = '\n'.join(f'{name}={value}' for name, value in values.items())
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_CLOEXEC) as notify_socket:
            notify_socket.setblocking(False)
            notify_socket.sendto(message.encode(), address)
    except BlockingIOError:
        pass                    # systemd is busy; the next sign of life brings the state again
    except OSError as problem:
        log(f"Could not tell systemd the state: '{problem}'")


def watchdog_ms() -> 'int':
    """How often systemd wants a sign of life, halved; 0 when it does not."""
    try:
        return int(os.environ.get('WATCHDOG_USEC', '0')) // 2000
    except ValueError:
        return 0


def end_on_errors(loop: 'EventLoop') -> 'None':
    """An error nobody caught ends the program, so that systemd starts a fresh one; GLib alone
    would go on with half a state. Only its kind and place are logged, never its text: that could
    hold what was typed."""
    def note(kind, _problem, trace, *_):
        log(f'Ending after an error of the kind {getattr(kind, "__name__", "unknown")}:')
        for frame in traceback.extract_tb(trace):
            log(f"  in '{os.path.basename(frame.filename)}', line {frame.lineno}, {frame.name}()")
        loop.end(1)

    sys.excepthook = note
    sys.unraisablehook = lambda info: note(info.exc_type, info.exc_value, info.exc_traceback)


class RemoteKeys:
    """Puts the parts together, and says how it stands."""

    def __init__(self, loop: 'EventLoop', environ, make_device):
        self._loop = loop
        self._environ = environ
        self._make_device = make_device
        self._folder = RuntimeFolder(environ)
        self._guard = None
        self._keyboard = None
        self._face = None
        self._user_file_problem = ''

    def start(self) -> 'None':
        """Raises NotPossible, OSError or GLib.Error when this cannot work."""
        self._folder.remove_portal_files()          # of a run that died
        settings = PortalSettings(self._environ, self._folder.path)
        back_end = settings.back_end()
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.set_exit_on_close(False)
        bus.connect('closed', lambda *_: self._loop.end(1))
        log(f"Asking the desktop's back end '{back_end.name}' about remote control "
            f"(for up to {BACK_END_LIMIT_MS // 1000} s) ...")
        properties = ask_remote_properties(bus, back_end.bus_name, BACK_END_LIMIT_MS)
        if 'version' not in properties:
            raise NotPossible(f"the desktop's back end '{back_end.name}' has no remote control")

        self._guard = SessionGuard(self._loop, self._session_changed, log)
        self._keyboard = VirtualKeyboard(self._make_device(), self._guard.may_type)
        self._face = PortalFace(self._loop, bus, back_end.bus_name, properties, self._keyboard, self._folder,
                                self.show_state, log)
        self._own_name(bus)
        self._guard.start()

        # From here on the portal finds us, and it may be started as soon as systemd knows.
        self._user_file_problem = settings.user_file_problem()
        settings.make_links()
        self._folder.write_portal_files(settings.own_settings())
        log(f"Ready, in front of the desktop's back end '{back_end.name}'.")
        tell_systemd(READY=1)
        self.show_state()

    def stop(self) -> 'None':
        """Take everything back: the files first, so that a portal started now goes past us."""
        self._folder.remove_portal_files()
        if self._face is not None:
            self._face.end_all()

    @staticmethod
    def _own_name(bus) -> 'None':
        answer = bus.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                               'RequestName', GLib.Variant('(su)', (OWN_BUS_NAME, NAME_DO_NOT_QUEUE)),
                               GLib.VariantType.new('(u)'), Gio.DBusCallFlags.NONE, BACK_END_LIMIT_MS, None)
        if answer.unpack()[0] != NAME_OWNED:
            raise OSError(f"another program has the bus name '{OWN_BUS_NAME}'")

    def _session_changed(self) -> 'None':
        if not self._guard.may_type():
            self._keyboard.let_go()
        self.show_state()

    def show_state(self) -> 'None':
        tell_systemd(STATUS=self._state())

    def show_life(self) -> 'None':
        tell_systemd(WATCHDOG=1, STATUS=self._state())

    def _state(self) -> 'str':
        if self._face is None or not self._face.attached():
            if self._user_file_problem:
                return f'Not in use: {self._user_file_problem}'
            return 'Ready. The desktop portal does not use it yet.'
        programs = self._face.programs()
        if not programs:
            return 'Ready. No program has remote control.'
        who = '1 program has' if programs == 1 else f'{programs} programs have'
        if not self._guard.may_type():
            return (f'{who} remote control. Their keys stay with the desktop while the session is '
                    'locked or not in front.')
        return f'{who} remote control. Their keys go through the virtual keyboard.'


def main(make_device=UinputDevice) -> 'int':
    if os.geteuid() == 0:
        log('This is for the user of a desktop session, not for root.')
        return 2
    if len(sys.argv) > 1:
        log('This program takes no arguments.')
        return 2
    loop = EventLoop()
    end_on_errors(loop)
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        loop.on_signal(number, loop.end)
    remote_keys = None
    try:
        remote_keys = RemoteKeys(loop, os.environ, make_device)
        remote_keys.start()
    except NotPossible as reason:
        log(f'Not possible here: {reason}.')
        tell_systemd(STATUS=f'Not possible here: {reason}.')    # not "ready": the start has failed
        return 1
    except (OSError, GLib.Error) as problem:
        log(f"Could not start: '{problem}'")
        tell_systemd(STATUS=f"Could not start: '{problem}'")
        if remote_keys is not None:
            remote_keys.stop()
        return 1
    pause_ms = watchdog_ms()
    if pause_ms:
        loop.every(pause_ms, remote_keys.show_life)
    status = loop.run()
    tell_systemd(STOPPING=1)
    remote_keys.stop()
    return status


if __name__ == '__main__':
    sys.exit(main())

# End of file #
