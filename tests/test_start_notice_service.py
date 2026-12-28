#!/usr/bin/env python3
"""
tests/test_start_notice_service.py

The start notice service's I/O shell ('scripts/toshy-start-notice.py', class Service), run as
a process of its own in a scratch folder, with stand-ins for everything outside it:
'systemctl' and 'journalctl' answer from a world file the test changes as it goes,
'notify-send' records its calls, the window program is a stand-in that records the words it
gets and says 'shown' when its world says so, '/proc' is a scratch folder, and NOTIFY_SOCKET
is a socket of the test's own (READY=1 and the status texts arrive there). No display, bus,
real 'systemctl' or real window is used.

  - A start: the service says READY=1, takes its look, gets the poke (SIGUSR1), opens the
    window on "starting", publishes 'splash pid=N', sends "ready" once the keymapper's line
    is in the journal, and is 'idle' again when the window has closed.
  - A window that maps late (7 s here) is kept: it gets "ready" before it maps, and no
    notification is sent. With no toolkit (status 5) the texts go to notifications, the
    outcome replacing "starting".
  - At its own start it finds the keymapper ready already: nothing is shown.
  - SIGTERM ends it with status 0, and its window with it. With notifications standing in
    for an unresolved start, 'stopped' replaces 'starting', within about a second even when
    the notification server hangs.
  - A first start with no session type yet: a 'starting' notification; the automatic
    restart that has it opens the window, and the notification is withdrawn once it shows.
  - The window's stderr: GTK's theme parser warnings are left out of the journal and
    counted in one line; the window's own lines and a traceback pass on as they came; a
    window that floods its stderr holds up nothing.
"""
__version__ = '20261222'

import os
import sys
import json
import time
import shutil
import signal
import socket
import secrets
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

NOTICE_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-start-notice.py')
READY_LINE = '(--) Ready to process input.'
KEYMAPPER_CMDLINE = ['/home/toshytester/.config/toshy/.venv/bin/python3',
                     '/home/toshytester/.config/toshy/.venv/bin/xwaykeyz', '-w', '-c',
                     '/home/toshytester/.config/toshy/toshy_config.py']
DEVICES = ('N: Name="Telink Wireless Receiver"\nH: Handlers=sysrq kbd leds event4\n\n'
           'N: Name="XWayKeyz (virtual) Keyboard"\nH: Handlers=sysrq kbd mouse1 event14\n\n')

SYSTEMCTL_STANDIN = r'''#!{python}
import os, sys, json
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, 'calls.log'), 'a', encoding='utf-8') as log_file:
    log_file.write(json.dumps(['systemctl'] + sys.argv[1:]) + '\n')
world = json.load(open(os.path.join(here, '..', 'world.json'), encoding='utf-8'))
args = sys.argv[1:]
if args[:2] == ['--user', 'show-environment']:
    for name, value in world['manager_env'].items():
        print(f'{{name}}={{value}}')
    sys.exit(0)
if args[:2] == ['--user', 'show'] and args[-1] == 'toshy-config.service':
    names = [args[index + 1] for index, arg in enumerate(args) if arg == '-p']
    for name in names:
        print(f"{{name}}={{world['config'].get(name, '')}}")
    sys.exit(0)
sys.exit(1)
'''

JOURNALCTL_STANDIN = r'''#!{python}
import os, sys, json
here = os.path.dirname(os.path.abspath(__file__))
world = json.load(open(os.path.join(here, '..', 'world.json'), encoding='utf-8'))
pid = message = None
for arg in sys.argv[1:]:
    if arg.startswith('_PID='):
        pid = arg[5:]
    elif arg.startswith('MESSAGE='):
        message = arg[8:]
lines = world['journal'].get(pid, [])
if message is not None:
    lines = [line for line in lines if line == message]
print('\n'.join(lines[:5]))
'''

NOTIFY_STANDIN = r'''#!{python}
import os, sys, json
here = os.path.dirname(os.path.abspath(__file__))
if '--help' in sys.argv:
    print('  -p, --print-id    Print the notification ID.')
    sys.exit(0)
with open(os.path.join(here, 'calls.log'), 'a', encoding='utf-8') as log_file:
    log_file.write(json.dumps(['notify-send'] + sys.argv[1:]) + '\n')
# A notification server that hangs on 'stopped' (the stop must not wait for it).
if os.path.exists(os.path.join(here, 'hang-on-stopped')) and 'Toshy was stopped.' in sys.argv:
    import time
    time.sleep(30)
# A notification server that takes 0.6 s for 'stopped': the call notes its start and its end.
if os.path.exists(os.path.join(here, 'slow-stopped')) and 'Toshy was stopped.' in sys.argv:
    import time
    with open(os.path.join(here, 'stopped.log'), 'a', encoding='utf-8') as log_file:
        log_file.write('began\n')
    time.sleep(0.6)
    with open(os.path.join(here, 'stopped.log'), 'a', encoding='utf-8') as log_file:
        log_file.write('ended\n')
if '--print-id' in sys.argv:
    print(42)
'''

# 'busctl' (and 'gdbus'): records the call (the withdrawal of a notification), answers empty.
BUSCTL_STANDIN = r'''#!{python}
import os, sys, json
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, 'calls.log'), 'a', encoding='utf-8') as log_file:
    log_file.write(json.dumps([os.path.basename(sys.argv[0])] + sys.argv[1:]) + '\n')
'''

# The window: records its arguments and every word; 'shown' on stdout when the world's
# 'window' says (after 'shown_after' seconds, or never), exits with 'exit' at once when set,
# closes 0.5 s after an outcome, at once on 'stopped' or EOF.
WINDOW_STANDIN = r'''
import os, sys, json, time, select
here = os.path.dirname(os.path.abspath(__file__))
world = json.load(open(os.path.join(here, '..', 'world.json'), encoding='utf-8'))
plan = world['window']
log_path = os.path.join(here, '..', 'window.log')
def note(entry):
    with open(log_path, 'a', encoding='utf-8') as log_file:
        log_file.write(json.dumps(entry) + '\n')
note({'args': sys.argv[1:], 'pid': os.getpid()})
for line in plan.get('stderr', []):
    sys.stderr.write(line + '\n')
for number in range(plan.get('stderr_flood', 0)):
    sys.stderr.write(f'(toshy-start-splash.py:{os.getpid()}): Gtk-WARNING **: 17:0{number % 7}:'
                     f'{number % 60:02d}.{number % 997:03d}: Theme parser error: '
                     f'gtk.css:{number}:{number % 13}-{number % 31}: No property named '
                     f'"-gtk-icon-effect"\n')
sys.stderr.flush()
if plan.get('exit') is not None:
    sys.exit(plan['exit'])
began = time.monotonic()
shown = False
close_at = None
pending = b''
while True:
    if not shown and plan.get('shown_after') is not None \
            and time.monotonic() - began >= plan['shown_after']:
        shown = True
        print('shown', flush=True)
        note({'shown': True})
    if shown and close_at is not None and time.monotonic() >= close_at:
        sys.exit(0)
    readable = select.select([0], [], [], 0.05)[0]
    if not readable:
        continue
    chunk = os.read(0, 4096)
    if not chunk:
        note({'eof': True})
        sys.exit(0)
    pending += chunk
    while b'\n' in pending:
        line, pending = pending.split(b'\n', 1)
        word = line.decode().strip()
        note({'word': word})
        if word == 'stopped':
            sys.exit(0)
        if word in ('ready', 'failed'):
            close_at = time.monotonic() + 0.5
        elif word == 'starting':
            close_at = None
'''

RUNNER = r'''
import sys, importlib.util
spec = importlib.util.spec_from_file_location('toshy_start_notice', sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.PROC_DIR = sys.argv[3]
sys.exit(module.Service(scripts_dir=sys.argv[2]).run())
'''


def write_program(path, text, executable=True):
    with open(path, 'w', encoding='utf-8') as program_file:
        program_file.write(text)
    if executable:
        os.chmod(path, 0o755)


class World:
    """A scratch folder with the stand-ins, the world file and a running service."""

    def __init__(self, root, config, journal=None, window=None, manager_env=None):
        self.root = str(root)
        self.bin = os.path.join(self.root, 'bin')
        self.scripts = os.path.join(self.root, 'scripts')
        self.proc = os.path.join(self.root, 'proc')
        for folder in (self.bin, self.scripts, os.path.join(self.proc, 'bus', 'input')):
            os.makedirs(folder, exist_ok=True)
        with open(os.path.join(self.proc, 'bus', 'input', 'devices'), 'w') as devices:
            devices.write(DEVICES)
        python = sys.executable
        write_program(os.path.join(self.bin, 'systemctl'), SYSTEMCTL_STANDIN.format(python=python))
        write_program(os.path.join(self.bin, 'journalctl'),
                      JOURNALCTL_STANDIN.format(python=python))
        write_program(os.path.join(self.bin, 'notify-send'), NOTIFY_STANDIN.format(python=python))
        for tool_name in ('busctl', 'gdbus'):
            write_program(os.path.join(self.bin, tool_name), BUSCTL_STANDIN.format(python=python))
        shutil.copy(NOTICE_PATH, os.path.join(self.scripts, 'toshy-start-notice.py'))
        write_program(os.path.join(self.scripts, 'toshy-start-splash.py'), WINDOW_STANDIN,
                      executable=False)
        write_program(os.path.join(self.root, 'runner.py'), RUNNER, executable=False)
        self.world = {'config': dict(config), 'journal': journal or {},
                      'window': window or {'shown_after': 0.2},
                      'manager_env': manager_env or {'XDG_SESSION_TYPE': 'wayland',
                                                     'WAYLAND_DISPLAY': 'wayland-0'}}
        self.save()
        # An abstract socket (a path in the run root is too long for AF_UNIX), with a name
        # no other run shares; the service is given it as '@name', as systemd may.
        self.notify_name = f'toshy-test-notify-{os.getpid()}-{secrets.token_hex(8)}'
        self.notify_path = '@' + self.notify_name
        self.notify_sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.notify_sock.bind('\0' + self.notify_name)
        self.notify_sock.setblocking(False)
        self.messages = []
        self.proc_handle = None

    def keymapper(self, pid):
        folder = os.path.join(self.proc, str(pid))
        os.makedirs(os.path.join(folder, 'fd'), exist_ok=True)
        with open(os.path.join(folder, 'cmdline'), 'w') as cmdline:
            cmdline.write('\0'.join(KEYMAPPER_CMDLINE) + '\0')
        for number, target in enumerate(['/dev/null', '/dev/uinput', '/dev/input/event14',
                                         '/dev/input/event4']):
            os.symlink(target, os.path.join(folder, 'fd', str(number)))

    def save(self):
        temp_path = os.path.join(self.root, 'world.json.new')
        with open(temp_path, 'w', encoding='utf-8') as world_file:
            json.dump(self.world, world_file)
        os.replace(temp_path, os.path.join(self.root, 'world.json'))

    def start(self):
        env = {'PATH': f"{self.bin}:/usr/bin:/bin", 'HOME': os.path.join(self.root, 'home'),
               'NOTIFY_SOCKET': self.notify_path, 'TOSHY_PYTHON': sys.executable,
               'DBUS_SESSION_BUS_ADDRESS': f"unix:path={self.root}/no-bus",
               'XDG_RUNTIME_DIR': self.root, 'LANG': 'C.UTF-8'}
        self.proc_handle = subprocess.Popen(
            [sys.executable, '-B', '-I', os.path.join(self.root, 'runner.py'),
             os.path.join(self.scripts, 'toshy-start-notice.py'), self.scripts, self.proc],
            env=env, cwd=self.root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, start_new_session=True)
        self.wait_for(lambda: any('READY=1' in message for message in self.read_messages()),
                      'READY=1')

    def read_messages(self):
        while True:
            try:
                self.messages.append(self.notify_sock.recv(4096).decode())
            except BlockingIOError:
                return self.messages

    def statuses(self):
        found = []
        for message in self.read_messages():
            found += [line[7:] for line in message.splitlines() if line.startswith('STATUS=')]
        return found

    def window_log(self):
        try:
            with open(os.path.join(self.root, 'window.log'), encoding='utf-8') as log_file:
                return [json.loads(line) for line in log_file if line.strip()]
        except FileNotFoundError:
            return []

    def window_words(self):
        return [entry['word'] for entry in self.window_log() if 'word' in entry]

    def calls(self, tool):
        try:
            with open(os.path.join(self.bin, 'calls.log'), encoding='utf-8') as log_file:
                return [call[1:] for call in map(json.loads, log_file) if call[0] == tool]
        except FileNotFoundError:
            return []

    def wait_for(self, check, what, limit=15):
        deadline = time.monotonic() + limit
        while not check():
            assert self.proc_handle.poll() is None or what == 'exit', \
                f'the service ended while waiting for {what}: {self.output()}'
            assert time.monotonic() < deadline, f'no {what} in {limit} s: {self.output()}'
            time.sleep(0.05)

    def output(self):
        if self.proc_handle is not None and self.proc_handle.poll() is not None:
            return self.proc_handle.stdout.read().decode('utf-8', 'replace')
        return '(still running)'

    def stop(self):
        """SIGTERM, then its exit status and output."""
        self.proc_handle.send_signal(signal.SIGTERM)
        status = self.proc_handle.wait(timeout=10)
        return status, self.proc_handle.stdout.read().decode('utf-8', 'replace')

    def close(self):
        if self.proc_handle is not None and self.proc_handle.poll() is None:
            self.proc_handle.kill()
            self.proc_handle.wait(timeout=5)
        for entry in self.window_log():
            if 'pid' in entry:
                try:
                    os.kill(entry['pid'], signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
        self.notify_sock.close()


def _config(pid, restarts=0, state='active'):
    return {'ActiveState': state, 'SubState': 'running' if state == 'active' else 'dead',
            'MainPID': str(pid), 'NRestarts': str(restarts), 'Result': 'success',
            'ExecMainStatus': '0', 'Environment': 'TERM=xterm PYTHONUNBUFFERED=1'}


def test_a_start_shows_starting_then_ready(tmp_path):
    world = World(tmp_path, _config(4377), journal={'4377': ['xwaykeyz v1.32.1']})
    world.keymapper(4377)
    try:
        world.start()
        world.proc_handle.send_signal(signal.SIGUSR1)
        world.wait_for(lambda: any(entry.get('shown') for entry in world.window_log()),
                       'the window')
        args = world.window_log()[0]['args']
        assert '--initial=starting' in args and '--status-file=-' in args
        assert any(arg.startswith('--text-ready=Toshy is ready.') for arg in args)
        world.wait_for(lambda: 'splash pid=4377' in world.statuses(), "'splash pid=4377'")
        time.sleep(1.5)
        assert world.window_words() == []
        world.world['journal']['4377'].append(READY_LINE)
        world.save()
        world.wait_for(lambda: world.window_words() == ['ready'], "'ready'")
        world.wait_for(lambda: world.statuses()[-1:] == ['idle'], "'idle' again")
        # A second poke for the same, ready keymapper shows nothing.
        world.proc_handle.send_signal(signal.SIGUSR1)
        time.sleep(1.0)
        assert len([entry for entry in world.window_log() if 'args' in entry]) == 1
        assert world.calls('notify-send') == []
        status, output = world.stop()
        assert status == 0, output
        assert "the keymapper is up (main process '4377')" in output, output
        assert "judging 'ready' by the journal rule" in output
    finally:
        world.close()


def test_a_late_window_is_kept_and_no_toolkit_falls_back(tmp_path):
    world = World(tmp_path / 'late', _config(4377), journal={'4377': ['xwaykeyz v1.32.1']},
                  window={'shown_after': 7.0})
    world.keymapper(4377)
    try:
        world.start()
        world.proc_handle.send_signal(signal.SIGUSR1)
        world.wait_for(lambda: world.window_log(), 'the window to start')
        world.world['journal']['4377'].append(READY_LINE)
        world.save()
        world.wait_for(lambda: world.window_words() == ['ready'], "'ready' before it maps")
        assert not any(entry.get('shown') for entry in world.window_log())
        world.wait_for(lambda: any(entry.get('shown') for entry in world.window_log()),
                       'the late window', limit=12)
        world.wait_for(lambda: world.statuses()[-1:] == ['idle'], "'idle'")
        assert world.calls('notify-send') == []
        assert world.stop()[0] == 0
    finally:
        world.close()
    world = World(tmp_path / 'none', _config(5120), journal={'5120': ['xwaykeyz v1.32.1']},
                  window={'exit': 5}, manager_env={'XDG_SESSION_TYPE': 'x11', 'DISPLAY': ':1'})
    world.keymapper(5120)
    try:
        world.start()
        world.proc_handle.send_signal(signal.SIGUSR1)
        world.wait_for(lambda: len(world.calls('notify-send')) == 1, "'starting' notified")
        world.world['journal']['5120'].append(READY_LINE)
        world.save()
        world.wait_for(lambda: len(world.calls('notify-send')) == 2, "'ready' notified")
        starting, ready = world.calls('notify-send')
        assert '--print-id' in starting and starting[-1].startswith('Toshy is starting.')
        assert '--replace-id=42' in ready and ready[-1].startswith('Toshy is ready.')
        status, output = world.stop()
        assert status == 0 and 'no usable toolkit or display' in output, output
    finally:
        world.close()


THEME_NOISE = [
    '',
    '(toshy-start-splash.py:4242): Gtk-WARNING **: 17:03:11.482: Theme parser error: '
    'gtk.css:73:1-17: No property named "-gtk-icon-shadow"',
    '(toshy-start-splash.py:4242): Gtk-WARNING **: 17:03:11.483: Theme parser warning: '
    'gtk-dark.css:1204:22-35: The :insensitive pseudo-class is deprecated',
    '(toshy-start-splash.py:4242): Gtk-WARNING **: 17:03:11.497: Theme parser error: '
    'gtk.css:2911:5-30: Expected a valid selector',
]
OWN_LINES = ["Toshy start splash: using gtk4; the toolkit's own colours (asking).",
             'Traceback (most recent call last):',
             '  File "/home/toshytester/.config/toshy/app/scripts/toshy-start-splash.py", line 9',
             "AttributeError: 'NoneType' object has no attribute 'set_text'"]


def test_window_stderr_leaves_out_theme_noise(tmp_path):
    lines = (THEME_NOISE[:3] + [OWN_LINES[0]] + THEME_NOISE[3:] * 1 + THEME_NOISE[1:3] * 4
             + OWN_LINES[1:] + ['Q' * 6000])
    noise_count = sum(1 for line in lines if 'Theme parser' in line)
    world = World(tmp_path / 'noise', _config(4377), journal={'4377': ['xwaykeyz v1.32.1']},
                  window={'shown_after': 0.2, 'stderr': lines})
    world.keymapper(4377)
    try:
        world.start()
        world.proc_handle.send_signal(signal.SIGUSR1)
        world.wait_for(lambda: any(entry.get('shown') for entry in world.window_log()),
                       'the window')
        world.world['journal']['4377'].append(READY_LINE)
        world.save()
        world.wait_for(lambda: world.statuses()[-1:] == ['idle'], "'idle' again")
        status, output = world.stop()
        assert status == 0, output
        assert 'Theme parser error' not in output, output
        assert 'Theme parser warning' not in output, output
        for line in OWN_LINES:
            assert line in output.splitlines(), (line, output)
        assert 'Q' * 4096 in output and 'Q' * 4097 not in output
        assert [line for line in output.splitlines() if line.startswith('Q')] == ['Q' * 4096]
        assert (f"left out {noise_count} GTK 'Theme parser' warning lines of the splash "
                f"window") in output, output
    finally:
        world.close()
    # A flood (about 3 MB) holds up neither the window's words nor the service.
    world = World(tmp_path / 'flood', _config(4390), journal={'4390': ['xwaykeyz v1.32.1']},
                  window={'shown_after': 0.2, 'stderr_flood': 30011})
    world.keymapper(4390)
    try:
        world.start()
        world.proc_handle.send_signal(signal.SIGUSR1)
        world.wait_for(lambda: any(entry.get('shown') for entry in world.window_log()),
                       'the window')
        world.world['journal']['4390'].append(READY_LINE)
        world.save()
        world.wait_for(lambda: world.statuses()[-1:] == ['idle'], "'idle' again", limit=30)
        status, output = world.stop()
        assert status == 0 and 'Theme parser error' not in output, output[-2000:]
        assert "left out 30011 GTK 'Theme parser' warning lines" in output, output[-2000:]
    finally:
        world.close()


def test_a_window_refused_at_login_is_tried_again(tmp_path):
    world = World(tmp_path / 'login', _config(4377), journal={'4402': ['xwaykeyz v1.32.1']},
                  manager_env={'WAYLAND_DISPLAY': 'wayland-0'})
    world.keymapper(4402)
    try:
        world.start()
        world.proc_handle.send_signal(signal.SIGUSR1)
        world.wait_for(lambda: len(world.calls('notify-send')) == 1, "'starting' notified")
        assert world.window_log() == []
        # The session's environment arrives; the config service restarts by itself.
        world.world['manager_env']['XDG_SESSION_TYPE'] = 'wayland'
        world.world['config'] = _config(4402, restarts=1)
        world.save()
        world.proc_handle.send_signal(signal.SIGUSR1)
        world.wait_for(lambda: any(entry.get('shown') for entry in world.window_log()),
                       'the window tried again')
        world.wait_for(lambda: world.calls('busctl'), 'the withdrawal')
        assert world.calls('busctl') == [['--user', 'call', 'org.freedesktop.Notifications',
                                          '/org/freedesktop/Notifications',
                                          'org.freedesktop.Notifications', 'CloseNotification',
                                          'u', '42']]
        world.world['journal']['4402'].append(READY_LINE)
        world.save()
        world.wait_for(lambda: world.window_words() == ['ready'], "'ready' in the window")
        assert len(world.calls('notify-send')) == 1
        status, output = world.stop()
        assert status == 0 and 'no graphical session (yet)' in output, output
    finally:
        world.close()


def test_a_stop_replaces_the_starting_notification(tmp_path):
    world = World(tmp_path / 'stop', _config(5120), journal={'5120': ['xwaykeyz v1.32.1']},
                  window={'exit': 5}, manager_env={'XDG_SESSION_TYPE': 'x11', 'DISPLAY': ':1'})
    world.keymapper(5120)
    write_program(os.path.join(world.bin, 'hang-on-stopped'), '', executable=False)
    try:
        world.start()
        world.proc_handle.send_signal(signal.SIGUSR1)
        world.wait_for(lambda: len(world.calls('notify-send')) == 1, "'starting' notified")
        began = time.monotonic()
        status, output = world.stop()
        took = time.monotonic() - began
        assert status == 0, output
        starting, stopped = world.calls('notify-send')
        assert starting[-1].startswith('Toshy is starting.')
        assert '--replace-id=42' in stopped and stopped[-1] == 'Toshy was stopped.'
        # The hanging notification server was given about a second (and the stop no more).
        assert took < 3, took
        assert "replacing the 'starting' notification with 'stopped'" in output, output
    finally:
        world.close()


def test_the_stopped_notification_outlives_the_stop_signal(tmp_path):
    """systemd stops the unit with SIGTERM to its whole cgroup: the 'stopped' notification,
    started as the service stops, runs to its end although its process group got SIGTERM
    (the service runs in a session of its own here, its process group standing for the
    cgroup)."""
    world = World(tmp_path / 'stop-group', _config(5130),
                  journal={'5130': ['xwaykeyz v1.32.1']}, window={'exit': 5},
                  manager_env={'XDG_SESSION_TYPE': 'x11', 'DISPLAY': ':1'})
    world.keymapper(5130)
    write_program(os.path.join(world.bin, 'slow-stopped'), '', executable=False)
    stopped_log = os.path.join(world.bin, 'stopped.log')

    def stopped_entries():
        try:
            with open(stopped_log, encoding='utf-8') as log_file:
                return log_file.read().split()
        except FileNotFoundError:
            return []
    try:
        world.start()
        world.proc_handle.send_signal(signal.SIGUSR1)
        world.wait_for(lambda: len(world.calls('notify-send')) == 1, "'starting' notified")
        began = time.monotonic()
        world.proc_handle.send_signal(signal.SIGTERM)
        world.wait_for(lambda: stopped_entries() == ['began'], "the 'stopped' call")
        os.killpg(world.proc_handle.pid, signal.SIGTERM)
        status = world.proc_handle.wait(timeout=10)
        took = time.monotonic() - began
        output = world.proc_handle.stdout.read().decode('utf-8', 'replace')
        assert status == 0, output
        assert stopped_entries() == ['began', 'ended'], (stopped_entries(), output)
        assert "showing 'stopped' in a notification." in output, output
        assert took < 3, took
    finally:
        world.close()


def test_finds_the_keymapper_ready_at_its_start_and_stops_cleanly(tmp_path):
    world = World(tmp_path / 'ready', _config(4377, restarts=2),
                  journal={'4377': ['xwaykeyz v1.32.1', READY_LINE]})
    world.keymapper(4377)
    try:
        world.start()
        world.wait_for(lambda: world.statuses()[-1:] == ['idle'], "'idle'")
        time.sleep(1.0)
        assert world.window_log() == [] and 'checking pid=4377' in world.statuses()
        status, output = world.stop()
        assert status == 0 and 'is ready already; nothing shown' in output, output
    finally:
        world.close()
    # SIGTERM while a window shows: the service ends with 0, and the window with it.
    world = World(tmp_path / 'term', _config(4390), journal={'4390': ['xwaykeyz v1.32.1']})
    world.keymapper(4390)
    try:
        world.start()
        world.proc_handle.send_signal(signal.SIGUSR1)
        world.wait_for(lambda: any(entry.get('shown') for entry in world.window_log()),
                       'the window')
        status, output = world.stop()
        assert status == 0, output
        window_pid = world.window_log()[0]['pid']
        deadline = time.monotonic() + 5
        while os.path.exists(f'/proc/{window_pid}') and time.monotonic() < deadline:
            time.sleep(0.05)
        assert any(entry.get('eof') for entry in world.window_log()), world.window_log()
    finally:
        world.close()

# End of File #
