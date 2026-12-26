#!/usr/bin/env python3
"""
tests/test_companion_stop_signal.py

Starts each window context D-Bus service (COSMIC, KWin, Polo, wlroots) as a child process on a
private dbus-daemon in the test's own folder, signals it at different moments of its life with
SIGTERM, SIGINT or SIGQUIT, and checks that it ends within a short limit with exit status 0, no
traceback, and a log line that names the signal received.

The moments:

  - 'gate': start-up, while the start gate runs (before main()).
  - 'bus': start-up in main(), while the session bus connection is made (the rest of start-up
    must not run after the signal: no Wayland connect, no kickstart launch).
  - 'connect' (COSMIC, wlroots): start-up in main(), inside a Wayland event callback that the
    stand-in display runs through cffi during the connect, as pywayland does.
  - 'event' (COSMIC, wlroots): the loop runs, inside a Wayland event callback (cffi again).
  - 'filter': the loop runs, inside dbus-python's message filter, which sees every incoming
    message (a call of a method the service does not have holds the filter for a moment).
  - 'busy': the loop runs while D-Bus calls (and, for COSMIC and wlroots, Wayland events) keep
    coming, at no particular point.

On main's code the 'connect', 'event' and 'filter' moments left the service running after it
logged that it was exiting: the SystemExit raised by the signal handler was swallowed by cffi or
by dbus-python.

What is real and what is a stand-in: the service scripts, GLib (PyGObject), dbus-python, cffi
and dbus-daemon are real. The start gate is replaced by one that says "start" (it sleeps first
in the 'gate' moment), pywayland's Display and the generated protocol modules by stand-ins, the
xwaykeyz logger by print(), the wlroots kickstart launch by a line of output, and the write to
'/proc/self/comm' goes to '/dev/null'. Nothing
here needs a compositor, KWin or a session bus. The children need a Python with 'gi', 'dbus'
and 'cffi' (the test venv has none of them; the system Python is tried), and 'dbus-daemon': the
tests are skipped without them, with the reason.
"""
__version__ = '20261224'

import os
import sys
import time
import shutil
import signal
import pytest
import tempfile
import selectors
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

SERVICES = {
    'cosmic':   dict(path=os.path.join(SHIPPED_DIR, 'cosmic-dbus-service', 'toshy_cosmic_dbus_service.py'),
                     bus_name='org.toshy.Cosmic', object_path='/org/toshy/Cosmic',
                     wayland_globals='ext_foreign_toplevel_list_v1'),
    'kwin':     dict(path=os.path.join(SHIPPED_DIR, 'kwin-dbus-service', 'toshy_kwin_dbus_service.py'),
                     bus_name='org.toshy.Plasma', object_path='/org/toshy/Plasma', wayland_globals=None),
    'polo':     dict(path=os.path.join(SHIPPED_DIR, 'polo-dbus-service', 'toshy_polo_dbus_service.py'),
                     bus_name='org.toshy.Polo', object_path='/org/toshy/Polo', wayland_globals=None),
    'wlroots':  dict(path=os.path.join(SHIPPED_DIR, 'wlroots-dbus-service', 'toshy_wlroots_dbus_service.py'),
                     bus_name='org.toshy.Wlroots', object_path='/org/toshy/Wlroots',
                     wayland_globals='zwlr_foreign_toplevel_manager_v1'),
}

# How long a service may take to end after the signal (it takes well under a second), and how
# long to wait for a moment to be reached
EXIT_LIMIT_SECS     = 2.5
REACH_LIMIT_SECS    = 15.0

CHILD_PYTHON_CANDIDATES = (sys.executable, '/usr/bin/python3', '/usr/bin/python3.13', '/usr/bin/python3.12',
                           '/usr/bin/python3.11', '/usr/bin/python3.10')

BUS_CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:path={socket_path}</listen>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
"""

# Runs a service script with the stand-ins described above. Arguments: the service script, the
# moment. Markers on stdout ('MOMENT <name>') say when a moment has been reached.
RUNNER_CODE = r'''
import os, sys, time, types, builtins, runpy

toshy_dir, service_path, moment = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, toshy_dir)

import cffi
import dbus.connection

ffi = cffi.FFI()


def busy(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        pass


def marker(name):
    print(f'MOMENT {name}', flush=True)


@ffi.callback('int(int)')
def through_cffi(token):
    """A Wayland event callback, called from C through cffi as pywayland does."""
    callback = pending_callbacks.pop(token)
    callback()
    return 0


pending_callbacks = {}


def call_through_cffi(callback):
    token = len(pending_callbacks) + 1
    pending_callbacks[token] = callback
    through_cffi(token)


# dbus-python's filter, held for a moment by a call of the method 'ProbeHoldFilter'
original_filter = dbus.connection.Connection._signal_func


def holding_filter(self, message):
    if moment == 'filter' and message.get_member() == 'ProbeHoldFilter':
        marker('filter')
        busy(1.5)
    return original_filter(self, message)


dbus.connection.Connection._signal_func = holding_filter

# The session bus connection, held for a moment in the 'bus' moments
real_session_bus = dbus.SessionBus


def holding_session_bus(*args, **kwargs):
    if moment in ('bus', 'bus-connect-fails'):
        marker(moment)
        busy(1.5)
    return real_session_bus(*args, **kwargs)


dbus.SessionBus = holding_session_bus

# The wlroots kickstart script is never run: a line says it would have been
import subprocess
real_popen = subprocess.Popen


def popen_without_kickstart(args, *more_args, **kwargs):
    if isinstance(args, (list, tuple)) and args and 'kickstart' in os.path.basename(str(args[0])):
        print(f'stand-in kickstart launch: {list(args)!r}', flush=True)
        raise FileNotFoundError(f'stand-in kickstart: {args[0]!r}')
    return real_popen(args, *more_args, **kwargs)


subprocess.Popen = popen_without_kickstart


def module(name, **attributes):
    new_module = types.ModuleType(name)
    new_module.__dict__.update(attributes)
    sys.modules[name] = new_module
    parent, _, child = name.rpartition('.')
    if parent in sys.modules:
        setattr(sys.modules[parent], child, new_module)
    return new_module


class StubProxy:
    def __init__(self):
        self.dispatcher = {}

    def destroy(self):
        pass


class StubRegistry(StubProxy):
    def bind(self, id_, interface, version):
        return StubProxy()


class StubDisplay:
    """pywayland's Display: the fd is a FIFO the test writes to, one byte an event."""

    def __init__(self, *args, **kwargs):
        self.registry = None
        self.fd = None
        self.globals_sent = False
        self.queued = 0

    def connect(self):
        print('stand-in display connecting', flush=True)
        if moment == 'bus-connect-fails':
            raise RuntimeError('stand-in: no compositor')
        self.fd = os.open(os.environ['STUB_EVENTS_FIFO'], os.O_RDONLY | os.O_NONBLOCK)
        if moment in ('connect', 'connect-fails'):
            def connecting():
                marker(moment)
                busy(1.5)
            call_through_cffi(connecting)
        if moment == 'connect-fails':
            raise RuntimeError('stand-in: the compositor went away')

    def get_fd(self):
        return self.fd

    def get_registry(self):
        self.registry = StubRegistry()
        return self.registry

    def _drain(self):
        try:
            return len(os.read(self.fd, 4096))
        except BlockingIOError:
            return 0

    def _dispatch_events(self, count):
        if self.registry is not None and not self.globals_sent and 'global' in self.registry.dispatcher:
            self.globals_sent = True
            for number, name in enumerate(filter(None, os.environ.get('STUB_GLOBALS', '').split(','))):
                call_through_cffi(lambda: self.registry.dispatcher['global'](self.registry, number + 1, name, 1))
        for _ in range(count):
            def event():
                if moment == 'event' and not os.environ.get('STUB_EVENT_DONE'):
                    os.environ['STUB_EVENT_DONE'] = '1'
                    marker('event')
                    busy(1.5)
                else:
                    busy(0.002)
            call_through_cffi(event)

    def roundtrip(self):
        self._dispatch_events(self._drain())

    def read(self):
        self.queued += self._drain()

    def dispatch(self):
        count, self.queued = self.queued, 0
        self._dispatch_events(count)

    def flush(self):
        return 0

    def disconnect(self):
        print('stand-in display disconnected', flush=True)
        if moment == 'cleanup':
            marker('cleanup')
            busy(10)


def log_line(*args, **kwargs):
    print(*args, flush=True)


module('pywayland')
module('pywayland.client', Display=StubDisplay)
module('xwaykeyz')
module('xwaykeyz.lib')
module('xwaykeyz.lib.logger', VERBOSE=False, debug=log_line, error=log_line)
handle_class = types.SimpleNamespace(state=types.SimpleNamespace(activated=types.SimpleNamespace(value=2)))
interface_class = type('StubInterface', (), {'version': 1})
for full_name, attributes in {
        'protocols.wlr_foreign_toplevel_management_unstable_v1.zwlr_foreign_toplevel_manager_v1': dict(
            ZwlrForeignToplevelManagerV1=interface_class, ZwlrForeignToplevelManagerV1Proxy=object,
            ZwlrForeignToplevelHandleV1=handle_class),
        'protocols.cosmic_toplevel_info_unstable_v1.zcosmic_toplevel_info_v1': dict(
            ZcosmicToplevelInfoV1=interface_class, ZcosmicToplevelInfoV1Proxy=object,
            ZcosmicToplevelHandleV1=handle_class),
        'protocols.ext_foreign_toplevel_list_v1.ext_foreign_toplevel_list_v1': dict(
            ExtForeignToplevelListV1=interface_class, ExtForeignToplevelListV1Proxy=object,
            ExtForeignToplevelHandleV1=object)}.items():
    parts = full_name.split('.')
    for depth in range(1, len(parts)):
        if '.'.join(parts[:depth]) not in sys.modules:
            module('.'.join(parts[:depth]))
    module(full_name, **attributes)

from toshy_common import companion_gate


def gate_says_start(companion, detect_fn, log_fn, log_prefix):
    if moment == 'gate':
        marker('gate')
        time.sleep(5)
    return companion_gate.CompanionVerdict(companion_gate.VERDICT_START, 'stand-in gate'), None


companion_gate.gate_companion = gate_says_start

real_open = builtins.open


def open_without_comm(file, *args, **kwargs):
    if file == '/proc/self/comm':
        return real_open(os.devnull, *args, **kwargs)
    return real_open(file, *args, **kwargs)


builtins.open = open_without_comm

from gi.repository import GLib
GLib.idle_add(lambda: marker('loop'))     # runs once the service's loop runs (returns None: once)

runpy.run_path(service_path, run_name='__main__')
'''

# Keeps D-Bus calls going to a service. Arguments: bus name, object path, mode ('calls' for a
# stream of GetActiveWindow calls, 'hold' for one call of 'ProbeHoldFilter').
CALLER_CODE = r'''
import sys, time, dbus
bus_name, object_path, mode = sys.argv[1], sys.argv[2], sys.argv[3]
bus = dbus.SessionBus()
pauses = [0.0, 0.003, 0.011, 0.0, 0.007, 0.02, 0.001]
count = 0
while not bus.name_has_owner(bus_name):
    time.sleep(0.02)
proxy = bus.get_object(bus_name, object_path, introspect=False)
if mode == 'hold':
    try:
        proxy.get_dbus_method('ProbeHoldFilter', bus_name)(timeout=10)
    except dbus.DBusException:
        pass
    sys.exit(0)
while True:
    try:
        proxy.get_dbus_method('GetActiveWindow', bus_name)()
    except dbus.DBusException:
        pass
    count += 1
    time.sleep(pauses[count % len(pauses)])
'''


def _child_python():
    """A Python with gi, dbus and cffi for the children, or None."""
    check = 'import cffi, dbus, dbus.mainloop.glib; from gi.repository import GLib'
    for candidate in CHILD_PYTHON_CANDIDATES:
        if not candidate or not os.path.isfile(candidate):
            continue
        try:
            result = subprocess.run([candidate, '-I', '-B', '-c', check], capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0:
            return candidate
    return None


@pytest.fixture(scope='module')
def child_python():
    python = _child_python()
    if python is None:
        pytest.skip("no Python with 'gi', 'dbus' and 'cffi' for the service children")
    if shutil.which('dbus-daemon') is None:
        pytest.skip("'dbus-daemon' not found")
    return python


@pytest.fixture
def private_bus():
    """A dbus-daemon of the test's own, in a folder of its own (a short path: 'tmp_path' can be
    longer than a socket path may be); stopped by its pid and the folder removed afterwards."""
    bus_dir = tempfile.mkdtemp(prefix='stopbus-')
    socket_path = os.path.join(bus_dir, 'bus.socket')
    config_path = os.path.join(bus_dir, 'bus.conf')
    with open(config_path, 'w') as config_file:
        config_file.write(BUS_CONFIG.format(socket_path=socket_path))
    daemon = subprocess.Popen([shutil.which('dbus-daemon'), f'--config-file={config_path}', '--nofork',
                               '--nopidfile'], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 10
        while not os.path.exists(socket_path) and time.monotonic() < deadline and daemon.poll() is None:
            time.sleep(0.02)
        if not os.path.exists(socket_path):
            daemon.kill()
            pytest.fail(f"the private dbus-daemon did not create '{socket_path}': "
                        f"{daemon.communicate()[1].decode('utf-8', 'replace')}")
        yield f'unix:path={socket_path}'
    finally:
        if daemon.poll() is None:
            daemon.terminate()
            try:
                daemon.wait(timeout=5)
            except subprocess.TimeoutExpired:
                daemon.kill()
                daemon.wait()
        daemon.stderr.close()
        shutil.rmtree(bus_dir, ignore_errors=True)


class ServiceRun:
    """One service child with its D-Bus callers and its Wayland event feed."""

    def __init__(self, python, tmp_path, bus_address, companion, moment, wayland_globals=None):
        self.python, self.companion, self.moment = python, companion, moment
        self.settings = SERVICES[companion]
        if wayland_globals is None:
            wayland_globals = self.settings['wayland_globals'] or ''
        self.output = b''
        self.callers = []
        runner_path = tmp_path / 'runner.py'
        runner_path.write_text(RUNNER_CODE)
        self.caller_path = tmp_path / 'caller.py'
        self.caller_path.write_text(CALLER_CODE)
        fifo_path = tmp_path / f'events-{moment}.fifo'
        os.mkfifo(fifo_path)
        self.feed_fd = os.open(fifo_path, os.O_RDWR | os.O_NONBLOCK)
        self.env = dict(os.environ, DBUS_SESSION_BUS_ADDRESS=bus_address, STUB_EVENTS_FIFO=str(fifo_path),
                        STUB_GLOBALS=wayland_globals)
        self.env.pop('PYTHONPATH', None)
        # '-u' as the launchers start the services
        self.process = subprocess.Popen([python, '-I', '-B', '-u', str(runner_path), SHIPPED_DIR,
                                         self.settings['path'], moment],
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=self.env,
                                        cwd=str(tmp_path))
        self.selector = selectors.DefaultSelector()
        self.selector.register(self.process.stdout, selectors.EVENT_READ)

    def start_caller(self, mode):
        self.callers.append(subprocess.Popen([self.python, '-I', '-B', str(self.caller_path),
                                              self.settings['bus_name'], self.settings['object_path'], mode],
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=self.env))

    def feed_events(self, count):
        try:
            os.write(self.feed_fd, b'e' * count)
        except BlockingIOError:
            pass

    def read_for(self, seconds, until_text=None):
        """Collect output for up to 'seconds', or until 'until_text' appears. True if it did."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if until_text is not None and until_text.encode() in self.output:
                return True
            for _key, _events in self.selector.select(timeout=0.05):
                chunk = os.read(self.process.stdout.fileno(), 65536)
                if not chunk:
                    self.selector.unregister(self.process.stdout)
                    return until_text is not None and until_text.encode() in self.output
                self.output += chunk
            if self.companion in ('cosmic', 'wlroots'):
                self.feed_events((len(self.output) % 3) + 1)
        return until_text is not None and until_text.encode() in self.output

    def signal_and_wait(self, signum):
        """Send 'signum'; return (exit status or None if still running, seconds taken)."""
        sent_at = time.monotonic()
        self.process.send_signal(signum)
        deadline = sent_at + EXIT_LIMIT_SECS
        while time.monotonic() < deadline and self.process.poll() is None:
            self.read_for(0.05)
        status = self.process.poll()
        elapsed = time.monotonic() - sent_at
        self.read_for(0.2)
        return status, elapsed

    def stop_everything(self):
        for process in [self.process] + self.callers:
            if process.poll() is None:
                process.kill()
            process.wait()
        try:
            self.read_for(0.1)
        except (OSError, ValueError):
            pass
        self.selector.close()
        self.process.stdout.close()
        os.close(self.feed_fd)

    def text(self):
        return self.output.decode('utf-8', 'replace')


def _signal_at(child_python, tmp_path, bus_address, companion, moment, signum):
    run = ServiceRun(child_python, tmp_path, bus_address, companion, moment)
    try:
        if moment in ('filter', 'busy', 'event'):
            assert run.read_for(REACH_LIMIT_SECS, 'MOMENT loop'), f'{companion}: no loop:\n{run.text()}'
            run.start_caller('calls')
        if moment == 'filter':
            run.start_caller('hold')
        if moment == 'busy':
            run.read_for(0.7)
            reached = run.process.poll() is None
        else:
            reached = run.read_for(REACH_LIMIT_SECS, f'MOMENT {moment}')
        assert reached, f"{companion}: the moment '{moment}' was not reached:\n{run.text()}"
        status, elapsed = run.signal_and_wait(signum)
        return status, elapsed, run.text()
    finally:
        run.stop_everything()


# Each service, each moment it has, and the signal sent then: an irregular mix of the three
CASES = [
    ('cosmic',  'gate',     signal.SIGQUIT),
    ('cosmic',  'connect',  signal.SIGTERM),
    ('cosmic',  'event',    signal.SIGTERM),
    ('cosmic',  'filter',   signal.SIGINT),
    ('cosmic',  'busy',     signal.SIGTERM),
    ('kwin',    'gate',     signal.SIGTERM),
    ('kwin',    'filter',   signal.SIGTERM),
    ('kwin',    'busy',     signal.SIGQUIT),
    ('kwin',    'filter',   signal.SIGINT),
    ('polo',    'busy',     signal.SIGINT),
    ('polo',    'filter',   signal.SIGQUIT),
    ('polo',    'gate',     signal.SIGTERM),
    ('wlroots', 'event',    signal.SIGQUIT),
    ('wlroots', 'gate',     signal.SIGINT),
    ('wlroots', 'filter',   signal.SIGTERM),
    ('wlroots', 'connect',  signal.SIGINT),
    ('wlroots', 'busy',     signal.SIGTERM),
]


@pytest.mark.parametrize('companion, moment, signum', CASES,
                         ids=[f'{case[0]}-{case[1]}-{signal.Signals(case[2]).name}' for case in CASES])
def test_service_ends_on_signal(child_python, private_bus, tmp_path, companion, moment, signum):
    status, elapsed, text = _signal_at(child_python, tmp_path, private_bus, companion, moment, signum)
    signal_name = signal.Signals(signum).name
    assert status is not None, (f"{companion}: still running {EXIT_LIMIT_SECS} s after '{signal_name}' at "
                                f"the moment '{moment}':\n{text}")
    assert status == 0, f"{companion}: exit status {status} after '{signal_name}' at '{moment}':\n{text}"
    assert 'Traceback' not in text and 'Exception ignored' not in text, f'{companion}:\n{text}'
    assert f"Signal '{signal_name}' received. Exiting." in text, f'{companion}:\n{text}'
    assert elapsed < EXIT_LIMIT_SECS


@pytest.mark.parametrize('companion, first, second', [('cosmic', signal.SIGTERM, signal.SIGINT),
                                                       ('wlroots', signal.SIGINT, signal.SIGQUIT)],
                         ids=['cosmic-SIGTERM-then-SIGINT', 'wlroots-SIGINT-then-SIGQUIT'])
def test_second_signal_during_cleanup_ends_the_service(child_python, private_bus, tmp_path, companion,
                                                       first, second):
    """The stand-in display takes 10 s to disconnect: a second signal then ends the service."""
    run = ServiceRun(child_python, tmp_path, private_bus, companion, 'cleanup')
    try:
        assert run.read_for(REACH_LIMIT_SECS, 'MOMENT loop'), run.text()
        run.start_caller('calls')
        run.read_for(0.4)
        run.process.send_signal(first)
        assert run.read_for(REACH_LIMIT_SECS, 'MOMENT cleanup'), run.text()
        status, elapsed = run.signal_and_wait(second)
        text = run.text()
    finally:
        run.stop_everything()
    assert status == 0, f'{companion}: exit status {status}:\n{text}'
    assert f"Signal '{signal.Signals(second).name}' received while stopping. Exiting now." in text, text
    assert 'Traceback' not in text, text


# A signal while main() connects to the session bus: start-up ends there with status 0
BUS_CASES = [
    ('kwin',    signal.SIGTERM),
    ('cosmic',  signal.SIGINT),
    ('wlroots', signal.SIGTERM),
    ('polo',    signal.SIGQUIT),
    ('wlroots', signal.SIGQUIT),
]


@pytest.mark.parametrize('companion, signum', BUS_CASES,
                         ids=[f'{case[0]}-{signal.Signals(case[1]).name}' for case in BUS_CASES])
def test_signal_during_bus_connection_ends_startup(child_python, private_bus, tmp_path, companion, signum):
    status, elapsed, text = _signal_at(child_python, tmp_path, private_bus, companion, 'bus', signum)
    signal_name = signal.Signals(signum).name
    assert status == 0, f"{companion}: exit status {status} after '{signal_name}' at 'bus':\n{text}"
    assert elapsed < EXIT_LIMIT_SECS
    assert f"Signal '{signal_name}' received. Exiting." in text, f'{companion}:\n{text}'
    assert 'Traceback' not in text and 'Exception ignored' not in text, f'{companion}:\n{text}'
    assert 'stand-in display connecting' not in text, f'{companion}: start-up went on:\n{text}'
    assert 'stand-in kickstart launch' not in text, f'{companion}:\n{text}'


def test_signal_during_wayland_connect_launches_no_kickstart(child_python, private_bus, tmp_path):
    """wlroots binds the toplevel manager in the connect's roundtrip, after the signal: the
    kickstart is not launched."""
    status, elapsed, text = _signal_at(child_python, tmp_path, private_bus, 'wlroots', 'connect', signal.SIGTERM)
    assert status == 0, f'wlroots: exit status {status}:\n{text}'
    assert elapsed < EXIT_LIMIT_SECS
    assert 'stand-in kickstart launch' not in text, text


@pytest.mark.parametrize('companion, moment, signum', [('cosmic', 'bus-connect-fails', signal.SIGTERM),
                                                       ('wlroots', 'connect-fails', signal.SIGINT),
                                                       ('cosmic', 'connect-fails', signal.SIGQUIT),
                                                       ('wlroots', 'bus-connect-fails', signal.SIGTERM)],
                         ids=['cosmic-bus', 'wlroots-connect', 'cosmic-connect', 'wlroots-bus'])
def test_failed_connect_after_signal_still_ends_with_zero(child_python, private_bus, tmp_path, companion,
                                                          moment, signum):
    """The Wayland connect fails after the signal: the recorded stop's 0 wins over "too early"."""
    status, elapsed, text = _signal_at(child_python, tmp_path, private_bus, companion, moment, signum)
    assert status == 0, f'{companion}: exit status {status} at {moment!r}:\n{text}'
    assert elapsed < EXIT_LIMIT_SECS
    assert 'Traceback' not in text, text


def test_wlroots_stops_itself_without_the_interface(child_python, private_bus, tmp_path):
    """A stop the service asks for from inside its loop (the compositor offers no toplevel
    manager) still ends it, with status 0 and its message."""
    run = ServiceRun(child_python, tmp_path, private_bus, 'wlroots', 'none', wayland_globals='')
    try:
        assert run.read_for(REACH_LIMIT_SECS, 'MOMENT loop'), run.text()
        run.start_caller('calls')
        deadline = time.monotonic() + 1.0 + EXIT_LIMIT_SECS
        while time.monotonic() < deadline and run.process.poll() is None:
            run.read_for(0.05)
        status = run.process.poll()
        run.read_for(0.2)
        text = run.text()
    finally:
        run.stop_everything()
    assert status == 0, f'wlroots: exit status {status}:\n{text}'
    assert 'TOSHY_WLR_DBUS_SVC: Probably not a wlroots environment. Exiting.' in text, text
    assert 'Traceback' not in text, text

# End of file #
