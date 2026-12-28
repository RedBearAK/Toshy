#!/usr/bin/env python3
"""
tests/remotekeys_scenarios.py

What 'tests/test_remotekeys_on_a_bus.py' runs, one scenario per process, in a Python that has
PyGObject:

    remotekeys_scenarios.py <folder 'remotekeys'> <bus address> <scenario>

The real program ('remotekeys.py') runs as a child on the private bus, its home, runtime folder
and settings folders inside the current folder. Its uinput device is replaced by one that writes
each key to a file. This process plays everything around it: the desktop's back end, the portal,
logind, systemd's notify socket and strangers, each with a connection of its own. The private bus
is the session bus and the system bus at once. Not a test module.
"""
__version__ = '20261227'

import os
import sys
import time
import fcntl
import signal
import socket
import inspect
import subprocess

from gi.repository import Gio, GLib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import ei_wire as wire               # noqa: E402

OWN_NAME        = 'org.freedesktop.impl.portal.desktop.remotekeys'
DESKTOP_NAME    = 'org.freedesktop.impl.portal.desktop.standin'
PORTAL_NAME     = 'org.freedesktop.portal.Desktop'
DESKTOP_PATH    = '/org/freedesktop/portal/desktop'
REMOTE          = 'org.freedesktop.impl.portal.RemoteDesktop'
SESSION         = 'org.freedesktop.impl.portal.Session'
REQUEST         = 'org.freedesktop.impl.portal.Request'
PROPERTIES      = 'org.freedesktop.DBus.Properties'
LOGIND_PATH     = '/org/freedesktop/login1/session/auto'
LOGIND_SESSION  = 'org.freedesktop.login1.Session'
SHIFT, CONTROL, LETTER_A, LETTER_C = 42, 29, 30, 46

REMOTE_XML = f'''<node><interface name="{REMOTE}">
<method name="CreateSession"><arg type="o" direction="in"/><arg type="o" direction="in"/>
  <arg type="s" direction="in"/><arg type="a{{sv}}" direction="in"/>
  <arg type="u" direction="out"/><arg type="a{{sv}}" direction="out"/></method>
<method name="Start"><arg type="o" direction="in"/><arg type="o" direction="in"/><arg type="s" direction="in"/>
  <arg type="s" direction="in"/><arg type="a{{sv}}" direction="in"/>
  <arg type="u" direction="out"/><arg type="a{{sv}}" direction="out"/></method>
<method name="NotifyPointerMotion"><arg type="o" direction="in"/><arg type="a{{sv}}" direction="in"/>
  <arg type="d" direction="in"/><arg type="d" direction="in"/></method>
<method name="NotifyPointerButton"><arg type="o" direction="in"/><arg type="a{{sv}}" direction="in"/>
  <arg type="i" direction="in"/><arg type="u" direction="in"/></method>
<method name="NotifyKeyboardKeycode"><arg type="o" direction="in"/><arg type="a{{sv}}" direction="in"/>
  <arg type="i" direction="in"/><arg type="u" direction="in"/></method>
<method name="NotifyKeyboardKeysym"><arg type="o" direction="in"/><arg type="a{{sv}}" direction="in"/>
  <arg type="i" direction="in"/><arg type="u" direction="in"/></method>
<method name="ConnectToEIS"><arg type="o" direction="in"/><arg type="s" direction="in"/>
  <arg type="a{{sv}}" direction="in"/><arg type="h" direction="out"/></method>
<property name="AvailableDeviceTypes" type="u" access="read"/>
<property name="version" type="u" access="read"/></interface></node>'''

CLOSE_XML = '<node><interface name="{}"><method name="Close"/><signal name="Closed"/></interface></node>'

LOGIND_XML = f'''<node><interface name="{LOGIND_SESSION}">
<property name="Active" type="b" access="read"/><property name="LockedHint" type="b" access="read"/>
<property name="Seat" type="(so)" access="read"/></interface></node>'''

HELPER_CODE = '''
import sys
folder, keys_path = sys.argv[1:]
sys.argv[1:] = []
sys.dont_write_bytecode = True
sys.path.insert(0, folder)
import os
import remotekeys
import virtual_keyboard

virtual_keyboard.SETTLE_SECS = float(os.environ.get('STAND_IN_SETTLE_SECS', virtual_keyboard.SETTLE_SECS))

class Recorder:
    def __init__(self):
        self.keys = open(keys_path, 'a')
    def write_key(self, code, pressed):
        if str(code) == os.environ.get('STAND_IN_BROKEN_KEY'):
            raise RuntimeError(f'no key {code}')
        self.keys.write(f'{code} {int(pressed)}\\n')
        self.keys.flush()

sys.exit(remotekeys.main(Recorder))
'''


CHECK_CODE = '''
import sys
sys.path.insert(0, sys.argv.pop(1))
import remotekeys
remotekeys.BACK_END_LIMIT_MS = 1500
import portal_check
sys.exit(portal_check.main())
'''


def wait_for(condition, what, limit=8.0):
    """Turn the loop until condition() is true and give its value."""
    context, deadline = GLib.MainContext.default(), time.monotonic() + limit
    while True:
        for _count in range(100):
            if not context.iteration(False):
                break
        value = condition()
        if value:
            return value
        assert time.monotonic() < deadline, f'waited {limit:g} s for: {what}'
        time.sleep(0.005)


def settle(seconds=0.25):
    """Time in which something that must not happen would happen."""
    until = time.monotonic() + seconds
    wait_for(lambda: time.monotonic() > until, 'time to pass')


class DesktopBackEnd:
    """The desktop's own back end; also what it does in the scenarios."""

    def __init__(self, bench):
        self.bench, self.calls, self.closed = bench, [], []
        self.response, self.devices, self.held_start = 0, 3, None
        self.hold_start = False
        self.odd_connection = None
        self.compositor_ends = []
        self.registered = set()
        self.bus = bench.connect()
        Gio.bus_own_name_on_connection(self.bus, DESKTOP_NAME, Gio.BusNameOwnerFlags.NONE, None, None)
        self.version = 2
        self.register(DESKTOP_PATH, REMOTE_XML)

    def register(self, path, xml):
        interface = Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0]
        if (path, interface.name) not in self.registered:
            self.registered.add((path, interface.name))
            self.number = self.bus.register_object(path, interface, self.called, self.property, None)

    def property(self, _bus, _sender, _path, _interface, name):
        return GLib.Variant('u', self.version if name == 'version' else 7)

    def called(self, _bus, _sender, path, interface, method, arguments, invocation):
        if method == 'Close':
            self.closed.append((interface, path))
            invocation.return_value(None)
            return
        self.calls.append((method, arguments.unpack()))
        if method == 'CreateSession':
            self.register(arguments.unpack()[1], CLOSE_XML.format(SESSION))
            invocation.return_value(GLib.Variant('(ua{sv})', (0, {'session_id': GLib.Variant('s', 'one')})))
        elif method == 'Start':
            self.register(arguments.unpack()[0], CLOSE_XML.format(REQUEST))
            if self.hold_start:
                self.held_start = invocation
            else:
                self.answer_start(invocation)
        elif method == 'ConnectToEIS':
            if self.odd_connection is not None:         # with no open file, or one that is no socket
                invocation.return_value_with_unix_fd_list(GLib.Variant('(h)', (0,)), self.odd_connection)
                return
            ours, theirs = socket.socketpair()
            ours.setblocking(False)
            self.compositor_ends.append(ours)
            fds = Gio.UnixFDList.new()
            invocation.return_value_with_unix_fd_list(GLib.Variant('(h)', (fds.append(theirs.fileno()),)), fds)
            theirs.close()
        elif method == 'NotifyKeyboardKeysym':
            invocation.return_dbus_error('org.freedesktop.portal.Error.NotAllowed', 'no such thing')
        else:
            invocation.return_value(None)

    def answer_start(self, invocation):
        results = {'devices': GLib.Variant('u', self.devices)} if self.devices is not None else {}
        invocation.return_value(GLib.Variant('(ua{sv})', (self.response, results)))

    def called_methods(self):
        return [method for method, _arguments in self.calls]


class Logind:
    def __init__(self, bench):
        self.state = {'Active': True, 'LockedHint': False, 'Seat': ('seat0', '/org/freedesktop/login1/seat/seat0')}
        self.bus = bench.connect()
        interface = Gio.DBusNodeInfo.new_for_xml(LOGIND_XML).interfaces[0]
        self.bus.register_object(LOGIND_PATH, interface, None, self.property, None)
        Gio.bus_own_name_on_connection(self.bus, 'org.freedesktop.login1', Gio.BusNameOwnerFlags.NONE, None, None)

    def property(self, _bus, _sender, _path, _interface, name):
        return GLib.Variant({'Seat': '(so)'}.get(name, 'b'), self.state[name])

    def change(self, path='/org/freedesktop/login1/session/_32', **state):
        self.state.update(state)
        self.announce(path, **state)

    def announce(self, path='/org/freedesktop/login1/session/_32', **state):
        """As logind says it: on the session's own path, not on 'auto'."""
        changed = {name: GLib.Variant('b', value) for name, value in state.items() if name != 'Seat'}
        self.bus.emit_signal(None, path, PROPERTIES, 'PropertiesChanged',
                             GLib.Variant('(sa{sv}as)', (LOGIND_SESSION, changed, [])))


class Bench:
    def __init__(self, program_folder, bus_address):
        self.program_folder, self.bus_address = program_folder, bus_address
        self.helper, self.log_path = None, os.path.abspath('helper.log')
        self.keys_path = os.path.abspath('keys')
        self.runtime = os.path.abspath('runtime')
        self.home = os.path.abspath('home')
        self.data = os.path.abspath('data')
        self.own = os.path.join(self.runtime, 'remotekeys')
        for folder in (self.runtime, self.home, os.path.join(self.data, 'xdg-desktop-portal', 'portals')):
            os.makedirs(folder)
        self.put('data/xdg-desktop-portal/portals/standin.portal',
                 f'[portal]\nDBusName={DESKTOP_NAME}\nInterfaces={REMOTE};\nUseIn=trial\n')
        self.put('data/xdg-desktop-portal/trial-portals.conf',
                 '[preferred]\ndefault=standin\norg.freedesktop.impl.portal.Settings=standin;other;\n')
        self.notify = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.notify.bind('notify')
        self.notify.setblocking(False)
        self.notified = []
        self.environ = dict(
            os.environ, HOME=self.home, XDG_RUNTIME_DIR=self.runtime, XDG_DATA_DIRS=self.data,
            XDG_CONFIG_DIRS=os.path.abspath('etc'), XDG_CURRENT_DESKTOP='Trial',
            NOTIFY_SOCKET=os.path.abspath('notify'), DBUS_SESSION_BUS_ADDRESS=bus_address,
            DBUS_SYSTEM_BUS_ADDRESS=bus_address, WATCHDOG_USEC='400000')
        for name in ('XDG_CONFIG_HOME', 'XDG_DATA_HOME'):
            self.environ.pop(name, None)
        self.logind = Logind(self)
        self.desktop = DesktopBackEnd(self)
        self.portal = None
        self.closed_signals = []

    @staticmethod
    def put(path, text):
        os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
        with open(path, 'w') as new_file:
            new_file.write(text)

    def connect(self):
        return Gio.DBusConnection.new_for_address_sync(
            self.bus_address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
            | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)

    # The program

    def start_helper(self, ready=True):
        self.notified.clear()
        with open(self.log_path, 'a') as log_file:
            self.helper = subprocess.Popen(
                [sys.executable, '-I', '-u', '-W', 'error::DeprecationWarning', '-W',
                 'ignore::DeprecationWarning:gi.events', '-c', HELPER_CODE,
                 self.program_folder, self.keys_path], env=self.environ, stdout=log_file, stderr=log_file)
        if ready:
            wait_for(lambda: 'READY=1' in self.states(), 'READY=1')

    def check(self, **environ):
        """The lines of 'portal_check.py'. Nothing may be there afterwards that was not before."""
        def everything():
            return sorted(os.path.join(parent, name) for top in (self.runtime, self.home, self.data)
                          for parent, folders, names in os.walk(top) for name in folders + names)
        before = everything()
        check = subprocess.Popen([sys.executable, '-I', '-B', '-c', CHECK_CODE, self.program_folder],
                                 env=dict(self.environ, **environ), stdout=subprocess.PIPE, text=True)
        wait_for(lambda: check.poll() is not None, 'the check to end')
        assert check.returncode == 0 and everything() == before
        return check.communicate()[0].splitlines()

    def end_helper(self, number=signal.SIGTERM):
        self.helper.send_signal(number)
        return self.helper_status()

    def helper_status(self):
        wait_for(lambda: self.helper.poll() is not None, 'the program to end')
        return self.helper.returncode

    def states(self):
        while True:
            try:
                self.notified += self.notify.recv(4096).decode().splitlines()
            except BlockingIOError:
                return self.notified

    def status_is(self, words):
        def last():
            texts = [line for line in self.states() if line.startswith('STATUS=')]
            return texts and words in texts[-1]
        wait_for(last, f"a status text with '{words}'")

    def log(self):
        with open(self.log_path) as log_file:
            return log_file.read()

    def keys(self):
        if not os.path.exists(self.keys_path):
            return []
        with open(self.keys_path) as keys_file:
            return [tuple(int(number) for number in line.split()) for line in keys_file]

    def keys_become(self, *expected):
        wait_for(lambda: self.keys() == list(expected), f'the keys {expected}, not {self.keys()}')

    # The portal

    def start_portal(self):
        """As the real one: reads the properties first, then takes its name."""
        self.portal = self.connect()
        properties = self.portal.call_sync(
            OWN_NAME, DESKTOP_PATH, PROPERTIES, 'GetAll', GLib.Variant('(s)', (REMOTE,)), None,
            Gio.DBusCallFlags.NONE, 3000, None).unpack()[0]
        self.portal.signal_subscribe(OWN_NAME, SESSION, 'Closed', None, None, Gio.DBusSignalFlags.NONE,
                                     lambda _bus, _sender, path, *_: self.closed_signals.append(path))
        self.portal_name_id = Gio.bus_own_name_on_connection(
            self.portal, PORTAL_NAME, Gio.BusNameOwnerFlags.NONE, None, None)
        wait_for(self.is_attached, 'the marker of an attached portal')
        return properties

    def left_sessions(self):
        with open(os.path.join(self.own, 'sessions'), encoding='utf-8') as sessions:
            return sessions.read()

    def is_attached(self):
        return os.path.exists(os.path.join(self.own, 'portal-attached'))

    def begin(self, method, signature, *values, path=DESKTOP_PATH, interface=REMOTE, bus=None):
        """A call on its way; the dict fills with 'answer' and 'fds', or 'error'."""
        outcome = {}

        def done(source, result):
            try:
                outcome['answer'], outcome['fds'] = source.call_with_unix_fd_list_finish(result)
            except GLib.Error as problem:
                outcome['error'] = Gio.DBusError.get_remote_error(problem) or problem.message
        arguments = GLib.Variant(signature, values) if signature else None
        (bus or self.portal).call_with_unix_fd_list(OWN_NAME, path, interface, method, arguments, None,
                                                    Gio.DBusCallFlags.NONE, 40000, None, None, done)
        return outcome

    def call(self, method, signature, *values, **where):
        outcome = self.begin(method, signature, *values, **where)
        wait_for(lambda: outcome, f'the answer to {method}')
        return outcome

    def create(self, path='/session/first'):
        return self.call('CreateSession', '(oosa{sv})', '/request/create', path, 'an.app', {})

    def start(self, path='/session/first'):
        return self.call('Start', '(oossa{sv})', '/request/start', path, 'an.app', '', {})

    def connect_input(self, path='/session/first'):
        """(the program's socket, the compositor's end) of an approved session."""
        outcome = self.call('ConnectToEIS', '(osa{sv})', path, 'an.app', {})
        assert 'answer' in outcome, outcome
        program = socket.socket(fileno=outcome['fds'].get(outcome['answer'].unpack()[0]))
        self.arrived_with_flags = fcntl.fcntl(program.fileno(), fcntl.F_GETFL)
        program.setblocking(False)
        compositor = self.desktop.compositor_ends[-1]
        compositor.sendall(b''.join(wire.announcements()))
        assert self.arrives(program, b''.join(wire.announcements()))
        return program, compositor

    def approved_input(self, path='/session/first'):
        self.create(path)
        self.start(path)
        return self.connect_input(path)

    def notify_key(self, code, state, path='/session/first'):
        return self.call('NotifyKeyboardKeycode', '(oa{sv}iu)', path, {}, code, state)

    @staticmethod
    def arrives(sock, expected):
        data = bytearray()

        def all_there():
            try:
                data.extend(sock.recv(1 << 16))
            except BlockingIOError:
                pass
            return len(data) >= len(expected)
        wait_for(all_there, f'{len(expected)} bytes')
        assert bytes(data) == expected
        return True

    @staticmethod
    def is_ended(sock):
        def ended():
            try:
                return not sock.recv(1 << 16)
            except BlockingIOError:
                return False
            except ConnectionResetError:
                return True
        wait_for(ended, 'the end of a connection')
        return True


# --- Scenarios: each function gets a Bench

def scenario_passes_calls_through(bench):
    bench.start_helper()
    assert bench.start_portal() == {'AvailableDeviceTypes': 7, 'version': 2}
    outcome = bench.create()
    assert outcome['answer'].unpack() == (0, {'session_id': 'one'})
    assert bench.start()['answer'].unpack() == (0, {'devices': 3})
    moved = bench.call('NotifyPointerMotion', '(oa{sv}dd)', '/session/first', {}, 1.5, -2.25)
    assert moved['answer'].unpack() == ()
    assert bench.desktop.calls[-1] == ('NotifyPointerMotion', ('/session/first', {}, 1.5, -2.25))
    refused = bench.call('NotifyKeyboardKeysym', '(oa{sv}iu)', '/session/first', {}, 0x61, 1)
    assert refused['error'] == 'org.freedesktop.portal.Error.NotAllowed'
    bench.status_is('1 program has remote control')


def scenario_takes_keys_from_the_socket(bench):
    bench.start_helper()
    bench.start_portal()
    program, compositor = bench.approved_input()
    assert bench.arrived_with_flags & os.O_NONBLOCK     # libei reads until nothing is left
    program.sendall(wire.key(SHIFT, 1) + wire.key(LETTER_A, 1) + wire.frame())
    assert bench.arrives(compositor, wire.frame())
    bench.keys_become((SHIFT, 1), (LETTER_A, 1))
    program.close()
    bench.keys_become((SHIFT, 1), (LETTER_A, 1), (SHIFT, 0), (LETTER_A, 0))
    assert bench.is_ended(compositor)
    second, _compositor = bench.connect_input()         # the session goes on
    second.sendall(wire.key(LETTER_C, 1))
    wait_for(lambda: bench.keys()[-1] == (LETTER_C, 1), 'the key of the second connection')


def scenario_takes_keys_from_calls(bench):
    bench.start_helper()
    bench.start_portal()
    bench.create()
    bench.start()
    bench.notify_key(SHIFT, 1)
    pressed_at = time.monotonic()
    bench.begin('NotifyPointerButton', '(oa{sv}iu)', '/session/first', {}, 0x110, 1)
    bench.begin('NotifyKeyboardKeycode', '(oa{sv}iu)', '/session/first', {}, LETTER_A, 1)
    while time.monotonic() < pressed_at + 0.035:
        assert bench.keys() == [(SHIFT, 1)] and 'NotifyPointerButton' not in bench.desktop.called_methods()
        wait_for(lambda: True, 'one turn')
    wait_for(lambda: 'NotifyPointerButton' in bench.desktop.called_methods(), 'the click')
    bench.keys_become((SHIFT, 1), (LETTER_A, 1))
    for code, state in ((0x7fffffff, 1), (-5, 1), (99, 1), (LETTER_C, 2)):
        bench.notify_key(code, state)
    passed_on = [arguments[2:] for method, arguments in bench.desktop.calls if method == 'NotifyKeyboardKeycode']
    assert passed_on == [(0x7fffffff, 1), (-5, 1), (99, 1), (LETTER_C, 2)]
    bench.call('Close', None, path='/session/first', interface=SESSION)
    bench.keys_become((SHIFT, 1), (LETTER_A, 1), (SHIFT, 0), (LETTER_A, 0))
    wait_for(lambda: bench.desktop.closed == [(SESSION, '/session/first')], 'Close at the back end')


def scenario_characters_wait_for_their_modifier(bench):
    bench.environ['STAND_IN_SETTLE_SECS'] = '0.5'
    bench.start_helper()
    bench.start_portal()
    bench.create()
    bench.start()
    bench.notify_key(CONTROL, 1)
    outcomes = [bench.begin('NotifyKeyboardKeysym', '(oa{sv}iu)', '/session/first', {}, 0x63, state)
                for state in (1, 0)]
    bench.begin('NotifyKeyboardKeycode', '(oa{sv}iu)', '/session/first', {}, CONTROL, 0)
    settle(0.25)
    assert 'NotifyKeyboardKeysym' not in bench.desktop.called_methods() and bench.keys() == [(CONTROL, 1)]
    wait_for(lambda: all(outcomes), 'the answers')
    assert bench.desktop.called_methods()[-2:] == ['NotifyKeyboardKeysym'] * 2
    bench.keys_become((CONTROL, 1), (CONTROL, 0))


def scenario_odd_answers_to_connect_go_through(bench):
    bench.start_helper()
    bench.start_portal()
    bench.create()
    bench.start()
    with open('no socket', 'w') as no_socket:
        for fds in (Gio.UnixFDList.new(), Gio.UnixFDList.new_from_array([os.dup(no_socket.fileno())])):
            bench.desktop.odd_connection = fds
            outcome = bench.call('ConnectToEIS', '(osa{sv})', '/session/first', 'an.app', {})
            assert outcome['answer'].unpack() == (0,), outcome
    assert bench.log().count("The desktop's own connection goes through") == 2
    bench.desktop.odd_connection = None
    bench.connect_input()


def scenario_error_nobody_caught_ends_the_program(bench):
    bench.environ['STAND_IN_BROKEN_KEY'] = '217'
    bench.start_helper()
    bench.start_portal()
    bench.create()
    bench.start()
    bench.notify_key(SHIFT, 1)
    bench.begin('NotifyKeyboardKeycode', '(oa{sv}iu)', '/session/first', {}, 217, 1)
    assert bench.helper_status() == 1
    assert bench.keys() == [(SHIFT, 1), (SHIFT, 0)]
    assert 'an error of the kind RuntimeError' in bench.log() and '217' not in bench.log()
    open(bench.log_path, 'w').close()                   # main() looks for errors in it


def scenario_only_the_portal_may_call(bench):
    bench.start_helper()
    denied = 'org.freedesktop.DBus.Error.AccessDenied'
    stranger = bench.connect()
    create = ('CreateSession', '(oosa{sv})', '/request/x', '/session/x', '', {})
    assert bench.call(*create, bus=stranger)['error'] == denied
    bench.start_portal()
    bench.approved_input()
    for method, signature, values in (
            (create[0], create[1], create[2:]),
            ('ConnectToEIS', '(osa{sv})', ('/session/first', '', {})),
            ('NotifyKeyboardKeycode', '(oa{sv}iu)', ('/session/first', {}, LETTER_A, 1))):
        assert bench.call(method, signature, *values, bus=stranger)['error'] == denied
    assert bench.call('Close', None, path='/session/first', interface=SESSION, bus=stranger)['error'] == denied
    settle()
    assert bench.keys() == [] and bench.desktop.closed == []
    assert bench.desktop.called_methods() == ['CreateSession', 'Start', 'ConnectToEIS']


def scenario_nothing_before_the_user_says_yes(bench):
    bench.start_helper()
    bench.start_portal()
    denied = 'org.freedesktop.DBus.Error.AccessDenied'
    connect = ('ConnectToEIS', '(osa{sv})', '/session/first', '', {})
    assert bench.call(*connect)['error'] == denied
    bench.create()
    assert bench.call(*connect)['error'] == denied
    bench.desktop.hold_start = True
    waiting = bench.begin('Start', '(oossa{sv})', '/request/start', '/session/first', '', '', {})
    wait_for(lambda: bench.desktop.held_start, 'Start at the back end')
    assert bench.call(*connect)['error'] == denied
    bench.notify_key(LETTER_A, 1)
    bench.call('Close', None, path='/request/start', interface=REQUEST)
    assert bench.desktop.closed == [(REQUEST, '/request/start')]
    bench.desktop.response = 1
    bench.desktop.answer_start(bench.desktop.held_start)
    wait_for(lambda: waiting, 'the answer to Start')
    assert waiting['answer'].unpack()[0] == 1
    assert bench.call(*connect)['error'] == denied
    assert 'ConnectToEIS' not in bench.desktop.called_methods() and bench.keys() == []


def scenario_pointer_only_session_keeps_the_desktops_socket(bench):
    bench.start_helper()
    bench.start_portal()
    for number, devices in enumerate((2, 6, 0, None)):
        path = f'/session/pointer{number}'
        bench.desktop.devices = devices
        program, compositor = bench.approved_input(path)
        program.sendall(wire.key(LETTER_A, 1))
        assert bench.arrives(compositor, wire.key(LETTER_A, 1))
        bench.notify_key(LETTER_A, 1, path)
        assert bench.desktop.called_methods()[-1] == 'NotifyKeyboardKeycode'
    assert bench.keys() == []


def scenario_session_not_in_front(bench):
    bench.start_helper()
    bench.start_portal()
    program, compositor = bench.approved_input()
    bench.status_is('go through the virtual keyboard')
    closed_states = [dict(Active=False), dict(LockedHint=True), dict(Seat=('', '/'))]
    open_state = dict(Active=True, LockedHint=False, Seat=('seat0', '/seat0'))
    expected = []
    for state in closed_states:
        program.sendall(wire.key(SHIFT, 1))
        expected += [(SHIFT, 1)]
        bench.keys_become(*expected)
        bench.logind.change(**state)
        expected += [(SHIFT, 0)]
        bench.keys_become(*expected)
        bench.status_is('stay with the desktop')
        program.sendall(wire.key(SHIFT, 0) + wire.key(LETTER_A, 1))
        assert bench.arrives(compositor, wire.key(LETTER_A, 1))
        bench.logind.change(**open_state)
        bench.status_is('go through the virtual keyboard')
        program.sendall(wire.key(LETTER_A, 0))
        assert bench.arrives(compositor, wire.key(LETTER_A, 0))
    assert bench.keys() == expected


def scenario_guard_is_closed_until_logind_has_answered(bench):
    sys.path.insert(0, bench.program_folder)
    os.environ['DBUS_SYSTEM_BUS_ADDRESS'] = bench.bus_address
    import event_loop
    import session_guard
    answers = []
    guard = session_guard.SessionGuard(event_loop.EventLoop(), lambda: answers.append(guard.may_type()), print)
    assert guard.may_type() is False
    guard.start()
    assert guard.may_type() is False
    wait_for(lambda: answers == [True], 'the answer of logind')
    # Closed by the signal itself, before logind is asked again (which here says that nothing changed)
    for number, state in enumerate((dict(Active=False), dict(LockedHint=True), dict(IdleHint=True, Active=False))):
        bench.logind.announce(**state)
        wait_for(lambda: answers == [True] + [False, True] * (number + 1), f'closed and open again: {answers}')
    bench.logind.announce(Active=True, LockedHint=False)
    settle()
    assert len(answers) == 7


def scenario_without_logind(bench):
    bench.logind.bus.close_sync(None)
    bench.start_helper()
    bench.start_portal()
    program, compositor = bench.approved_input()
    program.sendall(wire.key(LETTER_A, 1))
    assert bench.arrives(compositor, wire.key(LETTER_A, 1))
    assert bench.keys() == [] and 'no answer from logind' in bench.log()
    bench.logind = Logind(bench)
    bench.status_is('go through the virtual keyboard')


def scenario_stop_releases_and_ends_the_sessions(bench):
    bench.start_helper()
    bench.start_portal()
    program, compositor = bench.approved_input()
    program.sendall(wire.key(SHIFT, 1) + wire.key(LETTER_C, 1))
    bench.keys_become((SHIFT, 1), (LETTER_C, 1))
    assert bench.end_helper() == 0
    assert bench.keys()[2:] == [(SHIFT, 0), (LETTER_C, 0)]
    assert bench.is_ended(program) and bench.is_ended(compositor)
    wait_for(lambda: bench.closed_signals == ['/session/first'], 'the signal Closed')
    wait_for(lambda: bench.desktop.closed == [(SESSION, '/session/first')], 'Close at the back end')
    assert sorted(os.listdir(bench.own)) == ['portal-attached', 'sessions'] and bench.left_sessions() == ''


def scenario_killed_and_started_again(bench):
    bench.start_helper()
    bench.start_portal()
    program, compositor = bench.approved_input()
    assert bench.end_helper(signal.SIGKILL) == -signal.SIGKILL
    assert bench.is_ended(program) and bench.is_ended(compositor)
    # For whoever starts the portal again
    assert bench.is_attached() and bench.left_sessions() == f'{DESKTOP_NAME} /session/first\n'
    bench.portal.close_sync(None)
    bench.start_helper()
    wait_for(lambda: not bench.is_attached(), 'the marker to go')
    bench.start_portal()
    bench.approved_input('/session/second')


def scenario_portal_gone_and_back(bench):
    bench.start_helper()
    bench.start_portal()
    program, _compositor = bench.approved_input()
    program.sendall(wire.key(LETTER_A, 1))
    bench.keys_become((LETTER_A, 1))
    bench.portal.close_sync(None)
    bench.keys_become((LETTER_A, 1), (LETTER_A, 0))
    assert bench.is_ended(program)
    wait_for(lambda: not bench.is_attached(), 'the marker to go')
    wait_for(lambda: bench.desktop.closed == [(SESSION, '/session/first')], 'Close at the back end')
    bench.start_portal()
    program, _compositor = bench.approved_input()
    program.sendall(wire.key(LETTER_C, 1))
    wait_for(lambda: bench.keys()[-1] == (LETTER_C, 1), 'the key after the restart')


def scenario_portal_that_does_not_use_us(bench):
    bench.start_helper()
    portal = bench.connect()
    Gio.bus_own_name_on_connection(portal, PORTAL_NAME, Gio.BusNameOwnerFlags.NONE, None, None)
    settle()
    assert not bench.is_attached()
    bench.status_is('does not use it yet')


def scenario_back_end_gone(bench):
    bench.start_helper()
    bench.start_portal()
    program, _compositor = bench.approved_input()
    program.sendall(wire.key(LETTER_A, 1))
    bench.keys_become((LETTER_A, 1))
    bench.desktop.bus.close_sync(None)
    bench.keys_become((LETTER_A, 1), (LETTER_A, 0))
    wait_for(lambda: bench.closed_signals == ['/session/first'], 'the signal Closed')
    assert bench.is_ended(program)
    bench.desktop = DesktopBackEnd(bench)
    bench.approved_input()


def scenario_session_closed_by_the_desktop(bench):
    bench.start_helper()
    bench.start_portal()
    program, _compositor = bench.approved_input()
    program.sendall(wire.key(LETTER_A, 1))
    bench.keys_become((LETTER_A, 1))
    bench.connect().emit_signal(None, '/session/first', SESSION, 'Closed', None)    # a stranger's
    settle()
    assert bench.keys() == [(LETTER_A, 1)]
    bench.desktop.bus.emit_signal(None, '/session/first', SESSION, 'Closed', None)
    bench.keys_become((LETTER_A, 1), (LETTER_A, 0))
    wait_for(lambda: bench.closed_signals == ['/session/first'], 'the signal Closed')
    assert bench.is_ended(program)
    bench.status_is('No program has remote control')


def scenario_flood_of_calls_behind_clicks(bench):
    """Each click waits for the modifier before it. Clicks and modifiers without end come faster than
    that; no call may then wait longer than a second, or they would pile up here."""
    bench.start_helper()
    bench.start_portal()
    bench.create()
    bench.start()
    outcomes, clicks = [], []

    def begin(method, *values):
        outcomes.append(bench.begin(method, '(oa{sv}iu)', '/session/first', {}, *values))

    for number in range(700):
        begin('NotifyKeyboardKeycode', (SHIFT, CONTROL, SHIFT)[number % 3], (number // 3 + 1) % 2)
        for state in range(1 + number % 4):             # some with calls that only queue up behind it
            begin('NotifyPointerButton', 0x110, state)
            clicks.append(state)
    all_sent_at = time.monotonic()
    wait_for(lambda: all(outcomes), 'all answers', limit=20)
    assert time.monotonic() - all_sent_at < 4           # waited out one by one, about half a minute
    there = [arguments[3] for method, arguments in bench.desktop.calls if method == 'NotifyPointerButton']
    assert there == clicks, (len(there), len(clicks), {str(outcome.get('error')) for outcome in outcomes})


def scenario_calls_behind_a_click_wait_with_it(bench):
    bench.environ['STAND_IN_SETTLE_SECS'] = '0.9'
    bench.start_helper()
    bench.start_portal()
    bench.create()
    bench.start()
    outcomes = [bench.begin('NotifyKeyboardKeycode', '(oa{sv}iu)', '/session/first', {}, SHIFT, 1)]
    for number in range(300):
        outcomes.append(bench.begin('NotifyPointerButton', '(oa{sv}iu)', '/session/first', {}, 0x110, number % 3))
    outcomes.append(bench.begin('NotifyKeyboardKeycode', '(oa{sv}iu)', '/session/first', {}, SHIFT, 0))
    bench.keys_become((SHIFT, 1))
    assert not bench.desktop.called_methods().count('NotifyPointerButton')
    wait_for(lambda: all(outcomes), 'all answers', limit=20)
    clicks = [arguments[3] for method, arguments in bench.desktop.calls if method == 'NotifyPointerButton']
    assert clicks == [number % 3 for number in range(300)]
    bench.keys_become((SHIFT, 1), (SHIFT, 0))


def scenario_files_and_links(bench):
    settings = os.path.join(bench.home, '.config/xdg-desktop-portal/trial-portals.conf')
    portal = os.path.join(bench.home, '.local/share/xdg-desktop-portal/portals/remotekeys.portal')
    bench.start_helper()
    made = GLib.KeyFile()
    made.load_from_file(settings, GLib.KeyFileFlags.NONE)
    assert made.get_string('preferred', 'default') == 'standin'
    assert made.get_string('preferred', REMOTE) == 'remotekeys'
    assert list(made.get_string_list('preferred', 'org.freedesktop.impl.portal.Settings')) == ['standin', 'other']
    made.load_from_file(portal, GLib.KeyFileFlags.NONE)
    assert made.get_string('portal', 'DBusName') == OWN_NAME
    assert bench.end_helper() == 0
    for link in (settings, portal):
        assert os.path.islink(link) and not os.path.exists(link)
    bench.start_helper()                                # with its own links there already
    assert os.path.exists(settings) and os.path.exists(portal)
    assert bench.end_helper(signal.SIGKILL) and os.path.exists(settings)
    os.rename('data/xdg-desktop-portal/portals/standin.portal', 'gone')
    bench.start_helper(ready=False)
    assert bench.helper_status() == 1 and not os.path.exists(settings)


def scenario_users_own_file(bench):
    users = os.path.join(bench.home, '.config/xdg-desktop-portal/trial-portals.conf')
    text = '# mine\n[preferred]\ndefault=standin\n'
    bench.put(users, text)
    bench.start_helper()
    bench.status_is(f"add this line to '{users}', below [preferred]: {REMOTE}=remotekeys")
    assert not os.path.islink(users) and open(users).read() == text
    assert bench.end_helper() == 0
    text += f'{REMOTE}=remotekeys\n'
    bench.put(users, text)
    bench.start_helper()
    bench.status_is('Ready')
    assert bench.end_helper() == 0 and open(users).read() == text


def scenario_which_back_end(bench):
    sys.path.insert(0, bench.program_folder)
    import portal_files
    portal_files.SYSTEM_DATA_DIR = os.path.abspath('nothing')

    def found(desktops='Trial', **files):
        environ = dict(bench.environ, XDG_CURRENT_DESKTOP=desktops)
        for name, text in files.items():
            bench.put(paths[name], text)
        try:
            return portal_files.PortalSettings(environ, bench.own).back_end().name
        except portal_files.NotPossible as reason:
            return f'not possible: {reason}'
        finally:
            for name in files:
                os.unlink(paths[name])
    paths = {'home': f'{bench.home}/.config/xdg-desktop-portal/portals.conf',
             'home_trial': f'{bench.home}/.config/xdg-desktop-portal/trial-portals.conf',
             'etc': 'etc/xdg-desktop-portal/portals.conf',
             'other': 'data/xdg-desktop-portal/portals/another.portal',
             'silent': 'data/xdg-desktop-portal/portals/silent.portal'}
    other = f'[portal]\nDBusName=org.example.Another\nInterfaces=org.example.Thing;{REMOTE}\nUseIn=Fancy;Trial\n'
    silent = '[portal]\nDBusName=org.example.Silent\nInterfaces=org.example.Thing;\nUseIn=trial\n'

    assert found() == 'standin'
    assert found(other=other, home=f'[preferred]\n{REMOTE}=another\ndefault=standin\n') == 'another'
    assert found(other=other, home=f'[preferred]\n{REMOTE}=remotekeys;another;\n') == 'another'
    assert found(home=f'[preferred]\n{REMOTE}=remotekeys\n') == 'standin'
    assert found(silent=silent, etc='[preferred]\ndefault=silent;standin\n') == 'standin'
    assert found(home='[preferred]\ndefault=none\n').startswith('not possible: remote control is switched off')
    assert found(other=other, home_trial='[preferred]\ndefault=*\n') in ('another', 'standin')
    assert found(home='not a settings file') == 'standin'
    assert found(home='[preferred]\ndefault=missing\n') == 'standin'
    assert found(desktops='Fancy:GNOME', other=other) == 'another'
    assert found(desktops='../Odd:Plain').startswith('not possible: this desktop has no')
    assert found(desktops='').startswith('not possible: this desktop has no')


def scenario_no_remote_control_here(bench):
    bench.desktop.bus.close_sync(None)
    bench.start_helper(ready=False)
    assert bench.helper_status() == 1
    assert os.listdir(bench.own) == []
    bench.put('data/xdg-desktop-portal/trial-portals.conf', f'[preferred]\n{REMOTE}=none\n')
    bench.start_helper(ready=False)
    assert bench.helper_status() == 1
    bench.status_is('Not possible here: remote control is switched off')
    assert 'READY=1' not in bench.states()              # systemd counts it as a failed start


def scenario_check_says_what_the_program_would_find(bench):
    assert bench.check() == ['remote-control: yes (STANDIN)']
    assert not os.path.exists(bench.own)
    bench.start_helper()                                # and while it runs, with its links there
    bench.start_portal()
    assert bench.check() == ['remote-control: yes (STANDIN)']
    assert bench.is_attached() and bench.helper.poll() is None and bench.end_helper() == 0
    users = os.path.join(bench.home, '.config/xdg-desktop-portal/trial-portals.conf')
    os.unlink(users)
    bench.put(users, '[preferred]\ndefault=standin\n')
    assert bench.check() == ['remote-control: yes (STANDIN)', 'own-settings: no']
    bench.put(users, f'[preferred]\n{REMOTE}=none\n')
    assert bench.check()[0] == \
        "remote-control: no (remote control is switched off in '~/.config/xdg-desktop-portal/trial-portals.conf')"
    os.unlink(users)
    assert bench.check(XDG_CURRENT_DESKTOP='Plain:Odd') \
        == ['remote-control: no (this desktop has no remote control through the desktop portal)'], bench.check()


def scenario_check_of_back_ends_that_do_not_help(bench):
    bench.desktop.bus.unregister_object(bench.desktop.number)
    assert bench.check() == ["remote-control: no (the desktop's back end 'standin' does not offer it)"]
    bench.desktop.registered.clear()
    bench.desktop.register(DESKTOP_PATH, REMOTE_XML.replace('<property name="version" type="u" access="read"/>', ''))
    assert bench.check() == ["remote-control: no (the desktop's back end 'standin' has no remote control)"]
    bench.start_helper(ready=False)                     # which comes to the same
    assert bench.helper_status() == 1
    bench.status_is("Not possible here: the desktop's back end 'standin' has no remote control")
    bench.desktop.bus.close_sync(None)
    assert bench.check() == ["remote-control: not known (the desktop's back end 'standin' does not answer)"]
    assert bench.check(DBUS_SESSION_BUS_ADDRESS='unix:path=/nowhere') == ['remote-control: not known (no session bus)']


def scenario_back_end_that_is_not_ready_yet(bench):
    bench.desktop.bus.unregister_object(bench.desktop.number)
    bench.desktop.registered.clear()
    bench.start_helper(ready=False)
    settle(1.0)
    assert bench.helper.poll() is None and 'READY=1' not in bench.states()
    bench.desktop.register(DESKTOP_PATH, REMOTE_XML)
    wait_for(lambda: 'READY=1' in bench.states(), 'READY=1', limit=2)
    assert bench.start_portal() == {'AvailableDeviceTypes': 7, 'version': 2}


def scenario_name_taken(bench):
    other = bench.connect()
    Gio.bus_own_name_on_connection(other, OWN_NAME, Gio.BusNameOwnerFlags.NONE, None, None)
    settle()
    bench.start_helper(ready=False)
    assert bench.helper_status() == 1 and 'another program has the bus name' in bench.log()
    assert not os.path.lexists(os.path.join(bench.own, 'portals.conf'))


def scenario_signs_of_life(bench):
    bench.start_helper()
    wait_for(lambda: bench.states().count('WATCHDOG=1') >= 3, 'three signs of life')


def scenario_logs_no_keys(bench):
    bench.start_helper()
    bench.start_portal()
    program, _compositor = bench.approved_input()
    # 217 and 30311 are in none of our texts, line numbers aside
    for code, state in ((217, 1), (217, 0), (30311, 1), (30311, 7)):
        program.sendall(wire.key(code, state))
        bench.notify_key(code, state)
    program.sendall(b'\xff' * 40)
    assert bench.is_ended(program)
    assert bench.end_helper() == 0
    assert '217' not in bench.log() and '30311' not in bench.log()


def main():
    program_folder, bus_address, name = sys.argv[1:]
    bench = Bench(program_folder, bus_address)
    try:
        globals()[f'scenario_{name}'](bench)
        assert 'after an error' not in bench.log() if os.path.exists(bench.log_path) else True
    finally:
        if bench.helper is not None and bench.helper.poll() is None:
            bench.helper.kill()
            bench.helper.wait()
        if bench.helper is not None:
            print(bench.log())


if __name__ == '__main__':
    if sys.argv[1:] == ['--list']:
        print('\n'.join(name[len('scenario_'):] for name, thing in list(globals().items())
                        if name.startswith('scenario_') and inspect.isfunction(thing)))
    else:
        main()

# End of file #
