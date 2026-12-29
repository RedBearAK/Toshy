#!/usr/bin/env python3
"""
tests/test_window_check_sources.py

'toshy-window-check' where the compositor offers no window protocol: it shows the focused window
that Toshy itself gets ('toshy_common/window_check_sources.py'). The whole command runs against a
stand-in compositor without such a protocol and a private dbus-daemon. For KWin the real Toshy
KWin D-Bus service is on that bus (the bench of 'tests/test_kwin_load_by_path.py'); for GNOME a
stand-in shell with one of the extensions is, asked by the keymapper's real class.

Needs what that bench needs, and 'pywayland', 'dbus' and 'xwaykeyz' for the Python that runs the
tests; skipped without them.
"""
__version__ = '20261228'

import os
import re
import sys
import time
import shutil
import signal
import socket
import struct
import tempfile
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

for module_name in ('dbus', 'pywayland', 'xwaykeyz'):
    pytest.importorskip(module_name)

from tests.test_companion_stop_signal import child_python, private_bus     # noqa: F401 (fixtures)
from tests.test_kwin_load_by_path import Child, bench                       # noqa: F401 (fixture)
from tests.test_kwin_has_window import ask as report
from tests.test_window_check import COMMAND
from toshy_common import window_check_sources as sources
from toshy_common.window_check import PRIVACY_TEXT

NOTES       = ('notes.txt \u2014 Kate', 'org.kde.kate', 'kate')
OTHER_NOTES = ('other.txt \u2014 Kate', 'org.kde.kate', 'kate')
PANEL       = ('', 'plasmashell', 'plasmashell')
NAMELESS    = ('', '', '')

SHELL_CODE = r'''
import sys, dbus, dbus.service, dbus.mainloop.glib
from gi.repository import GLib
EXTENSION = 'org.gnome.Shell.Extensions.WindowsExt'
state = ['', '', 'closed']


class Extension(dbus.service.Object):
    @dbus.service.method(EXTENSION, out_signature='s')
    def FocusClass(self):
        return state[0]

    @dbus.service.method(EXTENSION, out_signature='s')
    def FocusTitle(self):
        return state[1]


class Shell(dbus.service.Object):
    @dbus.service.method('org.freedesktop.DBus.Properties', in_signature='ss', out_signature='v')
    def Get(self, _interface, name):
        assert name == 'OverviewActive', name
        return state[2] == 'overview'


def on_line(*_args):
    state[:] = sys.stdin.readline().rstrip('\n').split('|')
    return True


dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
bus = dbus.SessionBus()
shell = Shell(bus, '/org/gnome/Shell')
extension = Extension(bus, '/org/gnome/Shell/Extensions/WindowsExt') if sys.argv[1:] else None
bus.request_name('org.gnome.Shell')
GLib.io_add_watch(sys.stdin, GLib.IO_IN, on_line)
print('SHELL up', flush=True)
GLib.MainLoop().run()
'''


def _serve(listener):
    """A Wayland compositor that offers nothing: it only answers 'wl_display.sync'"""
    while True:
        try:
            connection = listener.accept()[0]
        except OSError:
            return
        with connection:
            data = b''
            while True:
                try:
                    chunk = connection.recv(4096)
                except OSError:
                    break
                if not chunk:
                    break
                data += chunk
                while len(data) >= 8 and len(data) >= struct.unpack('=I', data[4:8])[0] >> 16:
                    target, size_and_opcode = struct.unpack('=II', data[:8])
                    request, data = data[:size_and_opcode >> 16], data[size_and_opcode >> 16:]
                    if (target, size_and_opcode & 0xffff) == (1, 0):
                        callback = struct.unpack('=I', request[8:12])[0]
                        connection.sendall(struct.pack('=6I', callback, 12 << 16, 7, 1, 12 << 16 | 1, callback))


class Command(Child):
    """The running command. entries() is what the live view has shown, without the times."""

    def entries(self):
        live = self.read().partition('Followed until Ctrl+C')[2]
        return [' '.join(entry.split()) for entry in re.split(r'\n\d\d:\d\d:\d\d  ', live)[1:]]

    def wait_for_entries(self, *starts):
        """Exactly these entries, each given by how it starts, also after some more questions"""
        deadline = time.monotonic() + 15
        while len(self.entries()) < len(starts) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.read(0.3)
        entries = self.entries()
        assert len(entries) == len(starts), self.text()
        for entry, start in zip(entries, starts):
            assert entry.startswith(start), (entry, start)

    def interrupt(self):
        self.process.send_signal(signal.SIGINT)
        assert self.process.wait(timeout=10) == 0, self.read()


@pytest.fixture
def command(private_bus):                                         # noqa: F811
    """command(session type, window manager, *options) starts the command"""
    runtime_dir = tempfile.mkdtemp(prefix='toshy-wc-')
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(os.path.join(runtime_dir, 'wayland-bare'))
    listener.listen(2)
    threading.Thread(target=_serve, args=(listener,), daemon=True).start()
    run_env = {'PATH': '/usr/bin:/bin', 'HOME': runtime_dir, 'XDG_RUNTIME_DIR': runtime_dir,
                'WAYLAND_DISPLAY': 'wayland-bare', 'DBUS_SESSION_BUS_ADDRESS': private_bus,
                'PYTHONDONTWRITEBYTECODE': '1'}
    quick = COMMAND.replace('sys.exit(', 'window_check.ASK_PAUSE_SECS = 0.05\nsys.exit(')
    children = []

    def start(session_type, window_mgr, *options):
        children.append(Command([sys.executable, '-c', quick, SHIPPED_DIR, session_type, window_mgr, *options],
                                run_env, runtime_dir))
        return children[-1]

    try:
        yield start
    finally:
        for child in children:
            child.close()
        listener.close()
        shutil.rmtree(runtime_dir)


def shown(window):
    return f"app ID (class): '{window[1]}' title (name): '{window[0]}'"


def test_kwin_service_in_every_state(bench, command):                       # noqa: F811
    not_running, no_report = "Toshy's KWin D-Bus service ('org.toshy.Plasma') is not running", 'The service is running'
    view = command('wayland', 'kwin_wayland')
    expected = [not_running]
    view.wait_for_entries(*expected)

    bench.kwin(window=False)
    service = bench.start_service()
    expected += [no_report]
    view.wait_for_entries(*expected)
    for window in (NOTES, NOTES, OTHER_NOTES, PANEL, NAMELESS, PANEL):      # the repeat is not shown
        report(bench, *window)
        if window is not NOTES or shown(NOTES) not in expected:
            expected.append(shown(window))
        view.wait_for_entries(*expected)

    # It hangs, and goes on
    os.kill(service.process.pid, signal.SIGSTOP)
    expected.append("Toshy's KWin D-Bus service ('org.toshy.Plasma') is running, but gives no answer")
    view.wait_for_entries(*expected)
    os.kill(service.process.pid, signal.SIGCONT)
    expected.append(shown(PANEL))
    view.wait_for_entries(*expected)

    # It ends, and another one starts
    service.close()
    expected.append(not_running)
    view.wait_for_entries(*expected)
    bench.start_service()
    expected.append(no_report)
    view.wait_for_entries(*expected)
    report(bench, *OTHER_NOTES)
    expected.append(shown(OTHER_NOTES))
    view.wait_for_entries(*expected)
    view.interrupt()


def test_gnome_through_the_keymapper(bench, command, tmp_path):             # noqa: F811
    shell_path = tmp_path / 'shell.py'
    shell_path.write_text(SHELL_CODE)
    no_extension = 'No GNOME Shell extension tells Toshy the focused window'
    view = command('wayland', 'gnome-shell')
    view.wait_for_entries(no_extension)
    bare_shell = bench.child(Child, str(shell_path))
    bare_shell.wait_for('SHELL up')
    # Another text, without the name of an exception: now the shell is there, but no extension
    view.wait_for_entries(no_extension, no_extension)
    bare_shell.close()
    shell = bench.child(Child, str(shell_path), 'with extension')
    shell.wait_for('SHELL up')
    deadline = time.monotonic() + 30
    while not view.entries()[-1].startswith('no window has the focus') and time.monotonic() < deadline:
        time.sleep(0.05)
    before = len(view.entries())
    for line in ('org.gnome.Nautilus|Home|closed', 'org.gnome.Nautilus|Home|overview', '||closed',
                    'org.gnome.TextEditor|a \u2013 b|closed'):
        shell.process.stdin.write(f'{line}\n'.encode())
        shell.process.stdin.flush()
        count = len(view.entries())
        while len(view.entries()) == count and time.monotonic() < deadline:
            time.sleep(0.05)
    assert view.entries()[before:] == [
        shown(('Home', 'org.gnome.Nautilus')), shown(('gnome-shell-overview', 'gnome-shell-overview')),
        'no window has the focus', shown(('a \u2013 b', 'org.gnome.TextEditor'))], view.text()
    assert '(EE)' not in view.text() and '(DD)' not in view.text(), view.text()     # the keymapper's log
    view.interrupt()


EXTENSIONS_CODE = r'''
import dbus, dbus.service, dbus.mainloop.glib
from gi.repository import GLib


class Shell(dbus.service.Object):
    @dbus.service.method('org.freedesktop.DBus.Properties', in_signature='ss', out_signature='v')
    def Get(self, _interface, name):
        return {'ShellVersion': '49.10', 'UserExtensionsEnabled': True}[name]

    @dbus.service.method('org.gnome.Shell.Extensions', in_signature='s', out_signature='a{sv}')
    def GetExtensionInfo(self, uuid):
        return {'uuid': uuid, 'state': 2.0, 'enabled': False, 'description': "it's \"quoted\""}


dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
bus = dbus.SessionBus()
shell = Shell(bus, '/org/gnome/Shell')
bus.request_name('org.gnome.Shell')
print('SHELL up', flush=True)
GLib.MainLoop().run()
'''


@pytest.mark.skipif(not os.path.exists('/usr/bin/gdbus'), reason="needs the 'gdbus' command")
def test_state_of_toshys_own_gnome_extension(bench, command, tmp_path):     # noqa: F811
    text = command('wayland', 'gnome-shell', '--session').read_to_end()
    assert "'window-info@toshy.app'): its state is not known" in text, text
    shell_path = tmp_path / 'shell.py'
    shell_path.write_text(EXTENSIONS_CODE)
    bench.child(Child, str(shell_path)).wait_for('SHELL up')
    text = command('wayland', 'gnome-shell', '--session').read_to_end()
    assert "'window-info@toshy.app'), is switched off" in text, text
    assert 'gnome-extensions enable window-info@toshy.app' in text, text
    assert 'window-info' not in command('wayland', 'kwin_wayland', '--session').read_to_end()


@pytest.mark.parametrize('session_type, window_mgr, options, wanted, unwanted', [
    ('wayland', 'kwin_wayland', ['--list'], "'--list' cannot list", 'Followed until'),
    ('wayland', 'gnome-shell', ['--list'], "'--list' cannot list", 'Followed until'),
    ('x11', 'openbox', ['--list'], "'--list' cannot list", 'Followed until'),
    ('wayland', 'kwin_wayland', ['--session'], 'No setting is needed', "'--list'"),
    ('x11', 'openbox', ['--session'], 'Shift+Option+Cmd+I,I', "'--list'"),
    ('wayland', 'cinnamon', [], 'This command cannot show the windows here', 'Followed until'),
])
def test_ends_without_a_live_view(command, session_type, window_mgr, options, wanted, unwanted):
    child = command(session_type, window_mgr, *options)
    text = child.read_to_end()
    assert child.process.wait(timeout=10) == 0, text
    assert wanted in text and unwanted not in text and 'Traceback' not in text, text
    assert PRIVACY_TEXT not in text, 'no titles here'


def test_x11_without_an_x_server(command):
    view = command('x11', 'openbox')        # no 'DISPLAY' is set
    view.wait_for_entries('The X server at')
    assert PRIVACY_TEXT in view.text().partition('Followed until Ctrl+C')[0]
    view.interrupt()


def test_no_session_bus():
    """The address that the test fence sets names no bus"""
    source = sources.KWinServiceSource()
    for _again in range(3):
        assert 'D-Bus session bus' in source.ask()


def test_keymapper_class_that_fails_is_made_again(capsys):
    answers = [OSError('gone'), {'wm_class': '', 'wm_name': '', 'wndw_ctxt_error': True},
                {'wm_class': 'XTerm', 'wm_name': 'shell', 'wndw_ctxt_error': False}, KeyError('odd'),
                {'wm_class': '', 'wm_name': 'only a title', 'wndw_ctxt_error': False},
                {'wm_class': '', 'wm_name': '', 'wndw_ctxt_error': False}]
    made = []

    class Provider:
        def __init__(self):
            made.append(self)

        def get_window_context(self):
            print('(EE) a line of the log')
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

    source = sources.KeymapperSource(Provider, 'a stand-in', 'No answer.')
    assert [source.ask() for _question in range(6)] == [
        'No answer.\n(OSError)', 'No answer.', ('XTerm', 'shell'), 'No answer.\n(KeyError)',
        ('', 'only a title'), None]
    assert len(made) == 4
    assert capsys.readouterr().out == ''

# End of file #
