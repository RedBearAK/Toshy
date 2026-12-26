#!/usr/bin/env python3
"""
tests/test_config_start_notice.py

The config-only start's splash runner ('scripts/toshy-config-start-notice.py'), run as a
process of its own in a scratch folder: '/proc' is a scratch folder the test changes as it
goes (the keymapper's 'stat', 'cmdline' and open files, the input device list), the window
program is a stand-in that records its arguments, environment and words, and 'notify-send'
records its calls. No display, bus or real window is used.

  - The keymapper becomes ready (the devices rule): "starting", then "ready".
  - The keymapper's process ends early (gone, a zombie, its id taken by another process):
    "did not start", with the config-only failure text.
  - The limit (shortened here): "did not start" at the limit, not before.
  - The preference off: no window, no notification.
  - No window possible (no display; the window program ends with status 5): notifications,
    the outcome replacing "starting"; without a session bus, no notice and a log line.
  - A window that starts but never shows: at the outcome's deadline it is stopped and the
    outcome goes to a notification.
  - An empty or 'tty' session type with a display variable: the window gets one from it.
  - SIGTERM: the window is closed and the runner ends with 0.
  - The arguments: a '--limit' outside 1 to 600 seconds is refused like a bad '--pid'.
  - Its texts are the notice service's, except the failure text: on an ordinary machine and on
    a Steam Deck (DMI stand-in folder) the window gets the wording choose_texts() picked for
    "starting" and "ready" and the 'toshy-debug' failure text, and the module's tables stay
    as they were.
"""
__version__ = '20261223'

import os
import sys
import json
import time
import shutil
import signal
import sqlite3
import tempfile
import subprocess
import importlib.util

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

SCRIPTS_DIR = os.path.join(SHIPPED_DIR, 'scripts')
RUNNER_PATH = os.path.join(SCRIPTS_DIR, 'toshy-config-start-notice.py')
NOTICE_PATH = os.path.join(SCRIPTS_DIR, 'toshy-start-notice.py')

KEYMAPPER_PID = 5813
SHELL_CMDLINE = ['/usr/bin/bash', '/home/toshytester/.local/bin/toshy-config-start']
KEYMAPPER_CMDLINE = ['/home/toshytester/.config/toshy/.venv/bin/python3',
                     '/home/toshytester/.config/toshy/.venv/bin/xwaykeyz', '-w', '-c',
                     '/home/toshytester/.config/toshy/toshy_config.py']
# The kernel's device list: a keyboard, a mouse, a device without an event node, then the
# keymapper's virtual devices (the keyboard after its mouse), and one more keyboard after them.
DEVICES = ('N: Name="Telink Wireless Receiver"\nH: Handlers=sysrq kbd leds event4\n\n'
           'N: Name="Logitech USB Optical Mouse"\nH: Handlers=mouse0 event7\n\n'
           'N: Name="Power Button"\nH: Handlers=kbd\n\n'
           'N: Name="XWayKeyz (virtual) Mouse"\nH: Handlers=mouse2 event15\n\n'
           'N: Name="XWayKeyz (virtual) Keyboard"\nH: Handlers=sysrq kbd mouse1 event14\n\n'
           'N: Name="Apple Inc. Magic Keyboard"\nH: Handlers=sysrq kbd leds event21\n\n')
DEVICES_WITHOUT_VIRTUAL = DEVICES.split('N: Name="XWayKeyz')[0]
# The keymapper's open files: its own virtual devices only, then with real input devices.
VIRTUAL_FDS = ['/dev/null', '/dev/uinput', '/dev/input/event14', 'socket:[90211]',
               '/dev/input/event15']
INPUT_FDS = VIRTUAL_FDS + ['/dev/input/event4', 'pipe:[90377]', '/dev/input/event21']
FD_NUMBERS = (0, 1, 2, 5, 9, 10, 17, 18, 31)

WRAPPER = r'''
import sys, importlib.util
spec = importlib.util.spec_from_file_location('config_start_notice', sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
sys.exit(module.main(sys.argv[4:], proc_dir=sys.argv[2], dmi_root=sys.argv[3] or None))
'''

NOTIFY_STANDIN = r'''#!{python}
import os, sys, json
here = os.path.dirname(os.path.abspath(__file__))
if '--help' in sys.argv:
    print('  -p, --print-id    Print the notification ID.')
    sys.exit(0)
with open(os.path.join(here, 'calls.log'), 'a', encoding='utf-8') as log_file:
    log_file.write(json.dumps(['notify-send'] + sys.argv[1:]) + '\n')
if '--print-id' in sys.argv:
    print(73)
'''

# The window: records its arguments, its session type and every word; 'shown' on stdout after
# the plan's 'shown_after' seconds (never when None), exits with the plan's 'exit' at once when
# set, closes 0.3 s after an outcome once shown, at once on 'stopped' or on EOF without one.
WINDOW_STANDIN = r'''
import os, sys, json, time, select
here = os.path.dirname(os.path.abspath(__file__))
plan = json.load(open(os.path.join(here, '..', 'window-plan.json'), encoding='utf-8'))
log_path = os.path.join(here, '..', 'window.log')
def note(entry):
    with open(log_path, 'a', encoding='utf-8') as log_file:
        log_file.write(json.dumps(entry) + '\n')
note({'args': sys.argv[1:], 'pid': os.getpid(),
      'session_type': os.environ.get('XDG_SESSION_TYPE', '')})
if plan.get('exit') is not None:
    sys.exit(plan['exit'])
began = time.monotonic()
shown = False
outcome = None
close_at = None
stdin_open = True
pending = b''
while True:
    if not shown and plan.get('shown_after') is not None \
            and time.monotonic() - began >= plan['shown_after']:
        shown = True
        print('shown', flush=True)
        note({'shown': True})
        if outcome:
            close_at = time.monotonic() + 0.3
    if close_at is not None and time.monotonic() >= close_at:
        sys.exit(0)
    if not stdin_open:
        time.sleep(0.05)
        continue
    if not select.select([0], [], [], 0.05)[0]:
        continue
    chunk = os.read(0, 4096)
    if not chunk:
        note({'eof': True})
        stdin_open = False
        if outcome is None:
            sys.exit(0)
        continue
    pending += chunk
    while b'\n' in pending:
        line, pending = pending.split(b'\n', 1)
        word = line.decode().strip()
        note({'word': word})
        if word == 'stopped':
            sys.exit(0)
        if word in ('ready', 'failed'):
            outcome = word
            if shown:
                close_at = time.monotonic() + 0.3
'''


def load_notice():
    spec = importlib.util.spec_from_file_location('notice_for_test', NOTICE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


NOTICE = load_notice()


def write_program(path, text, executable=True):
    with open(path, 'w', encoding='utf-8') as program_file:
        program_file.write(text)
    if executable:
        os.chmod(path, 0o755)


def stat_line(pid, state='S', start='4410923'):
    # The command name holds a ')' and a space, as a name may.
    fields = [state, '1', str(pid), str(pid)] + ['0'] * 15 + [start] + ['0'] * 10
    return f"{pid} (xway) keyz) {' '.join(fields)}\n"


class Scene:
    """A scratch folder with the runner, the notice module, the stand-ins and a /proc."""

    def __init__(self, root, window_plan=None, display=True, session_type='x11'):
        self.root = str(root)
        self.bin = os.path.join(self.root, 'bin')
        self.scripts = os.path.join(self.root, 'scripts')
        self.proc = os.path.join(self.root, 'proc')
        self.home = os.path.join(self.root, 'home')
        for folder in (self.bin, self.scripts, self.home,
                       os.path.join(self.proc, 'bus', 'input')):
            os.makedirs(folder, exist_ok=True)
        self.devices(DEVICES)
        write_program(os.path.join(self.bin, 'notify-send'),
                      NOTIFY_STANDIN.format(python=sys.executable))
        shutil.copy(RUNNER_PATH, os.path.join(self.scripts, 'toshy-config-start-notice.py'))
        shutil.copy(NOTICE_PATH, os.path.join(self.scripts, 'toshy-start-notice.py'))
        write_program(os.path.join(self.scripts, 'toshy-start-splash.py'), WINDOW_STANDIN,
                      executable=False)
        write_program(os.path.join(self.root, 'wrapper.py'), WRAPPER, executable=False)
        with open(os.path.join(self.root, 'window-plan.json'), 'w') as plan_file:
            json.dump(window_plan or {'shown_after': 0.2}, plan_file)
        self.env = {'PATH': f'{self.bin}:/usr/bin:/bin', 'HOME': self.home,
                    'TOSHY_PYTHON': sys.executable, 'LANG': 'C.UTF-8',
                    'DBUS_SESSION_BUS_ADDRESS': f'unix:path={self.root}/no-bus'}
        if session_type is not None:
            self.env['XDG_SESSION_TYPE'] = session_type
        if display:
            self.env['DISPLAY'] = ':7'
        self.handle = None
        self.dmi = ''                   # a DMI stand-in folder ('' for the module's default)

    def with_machine(self, sys_vendor, product_name):
        """The handheld table's module beside the notice module (as in an install) and a DMI
        stand-in folder for the machine."""
        common = os.path.join(self.root, 'toshy_common')
        os.makedirs(common)
        for name in ('__init__.py', 'builtin_input_devices.py'):
            shutil.copy(os.path.join(SHIPPED_DIR, 'toshy_common', name), common)
        self.dmi = os.path.join(self.root, 'dmi')
        os.makedirs(self.dmi)
        for file_name, value in (('sys_vendor', sys_vendor), ('product_name', product_name)):
            with open(os.path.join(self.dmi, file_name), 'w', encoding='utf-8') as dmi_file:
                dmi_file.write(value + '\n')

    def devices(self, text):
        with open(os.path.join(self.proc, 'bus', 'input', 'devices'), 'w') as devices_file:
            devices_file.write(text)

    def process(self, cmdline, fds=(), state='S', start='4410923', pid=KEYMAPPER_PID):
        """The process folder of 'pid' as given. It is written whole beside the last one, and a link
        is moved over to it: the notice looks all the time, and a missing folder means an ended process."""
        folder = tempfile.mkdtemp(prefix='process-', dir=self.root)
        os.mkdir(os.path.join(folder, 'fd'))
        with open(os.path.join(folder, 'stat'), 'w') as stat_file:
            stat_file.write(stat_line(pid, state, start))
        with open(os.path.join(folder, 'cmdline'), 'w') as cmdline_file:
            cmdline_file.write('\0'.join(cmdline) + '\0')
        for number, target in zip(FD_NUMBERS, fds):
            os.symlink(target, os.path.join(folder, 'fd', str(number)))
        new_link = os.path.join(folder, 'link')
        os.symlink(folder, new_link)
        os.replace(new_link, os.path.join(self.proc, str(pid)))

    def gone(self, pid=KEYMAPPER_PID):
        os.unlink(os.path.join(self.proc, str(pid)))

    def preference(self, value):
        folder = os.path.join(self.home, '.config', 'toshy')
        os.makedirs(folder, exist_ok=True)
        with sqlite3.connect(os.path.join(folder, 'toshy_user_preferences.sqlite')) as cnxn:
            cnxn.execute('CREATE TABLE config_preferences (name TEXT PRIMARY KEY, value TEXT)')
            cnxn.execute('INSERT INTO config_preferences VALUES (?, ?)',
                         ('start_splash', value))

    def start(self, *extra, args=None):
        """The runner with '--pid' and 'extra', or with 'args' alone."""
        args = list(args) if args is not None else [f'--pid={KEYMAPPER_PID}'] + list(extra)
        self.handle = subprocess.Popen(
            [sys.executable, '-B', '-I', os.path.join(self.root, 'wrapper.py'),
             os.path.join(self.scripts, 'toshy-config-start-notice.py'), self.proc,
             self.dmi] + list(args),
            env=self.env, cwd=self.root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, start_new_session=True)
        self.began = time.monotonic()

    def finish(self, limit=30):
        """Its exit status and output, once it ends (within 'limit' seconds)."""
        try:
            out, _ = self.handle.communicate(timeout=limit)
        except subprocess.TimeoutExpired:
            self.handle.kill()
            out, _ = self.handle.communicate(timeout=5)
            raise AssertionError(f'the runner did not end in {limit} s: {out.decode()}')
        return self.handle.returncode, out.decode('utf-8', 'replace')

    def window_log(self):
        try:
            with open(os.path.join(self.root, 'window.log'), encoding='utf-8') as log_file:
                return [json.loads(line) for line in log_file if line.strip()]
        except FileNotFoundError:
            return []

    def words(self):
        return [entry['word'] for entry in self.window_log() if 'word' in entry]

    def notifications(self):
        try:
            with open(os.path.join(self.bin, 'calls.log'), encoding='utf-8') as log_file:
                return [json.loads(line)[1:] for line in log_file if line.strip()]
        except FileNotFoundError:
            return []

    def wait_for(self, check, what, limit=10):
        deadline = time.monotonic() + limit
        while not check():
            assert time.monotonic() < deadline, f'no {what} in {limit} s'
            time.sleep(0.05)

    def close(self):
        if self.handle is not None and self.handle.poll() is None:
            self.handle.kill()
            self.handle.wait(timeout=5)
        for entry in self.window_log():
            if 'pid' in entry:
                try:
                    os.kill(entry['pid'], signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass


def test_ready_after_the_exec_shows_starting_then_ready(tmp_path):
    scene = Scene(tmp_path)
    # The shell first; it becomes the keymapper ('exec'), with only its virtual devices open,
    # then with real ones.
    scene.process(SHELL_CMDLINE)
    try:
        scene.start()
        scene.wait_for(lambda: any(entry.get('shown') for entry in scene.window_log()),
                       'the window')
        scene.process(KEYMAPPER_CMDLINE, VIRTUAL_FDS)
        time.sleep(2.5)
        assert scene.words() == [], scene.words()
        scene.process(KEYMAPPER_CMDLINE, INPUT_FDS)
        status, output = scene.finish()
        assert status == 0, output
        assert scene.words() == ['ready'], (scene.words(), output)
        assert '--initial=starting' in scene.window_log()[0]['args'], output
        assert 'the keymapper is ready after' in output and "showing 'ready'" in output, output
        assert scene.notifications() == [], scene.notifications()
    finally:
        scene.close()


def test_keymapper_that_ends_early_gives_did_not_start(tmp_path):
    # Three ways to end: the process gone, a zombie, its id taken by a later process.
    for how in ('gone', 'zombie', 'reused'):
        scene = Scene(tmp_path / how)
        scene.process(KEYMAPPER_CMDLINE, VIRTUAL_FDS)
        try:
            scene.start('--limit=40')
            scene.wait_for(lambda: any(entry.get('shown') for entry in scene.window_log()),
                           'the window')
            time.sleep(1.2)
            if how == 'gone':
                scene.gone()
            elif how == 'zombie':
                scene.process([], state='Z')
            else:
                scene.process(KEYMAPPER_CMDLINE, INPUT_FDS, start='4419806')
            ended_at = time.monotonic()
            status, output = scene.finish()
            assert status == 0, output
            assert scene.words() == ['failed'], (how, scene.words(), output)
            assert time.monotonic() - ended_at < 8, (how, output)
            assert f"process '{KEYMAPPER_PID}' ended" in output, (how, output)
        finally:
            scene.close()


def test_the_limit_gives_did_not_start_at_the_limit(tmp_path):
    scene = Scene(tmp_path)
    scene.devices(DEVICES_WITHOUT_VIRTUAL)
    scene.process(KEYMAPPER_CMDLINE, INPUT_FDS)
    try:
        scene.start('--limit=4')
        scene.wait_for(lambda: any(entry.get('shown') for entry in scene.window_log()),
                       'the window')
        scene.wait_for(lambda: scene.words(), 'a word', limit=10)
        took = time.monotonic() - scene.began
        status, output = scene.finish()
        assert scene.words() == ['failed'], (scene.words(), output)
        assert 3.5 <= took < 7, (took, output)
        assert 'was not ready 4 s after the start' in output, output
    finally:
        scene.close()


def test_preference_off_shows_nothing(tmp_path):
    scene = Scene(tmp_path)
    scene.preference('False')
    scene.process(KEYMAPPER_CMDLINE, INPUT_FDS)
    try:
        scene.start()
        status, output = scene.finish(limit=10)
        assert status == 0, output
        assert scene.window_log() == [] and scene.notifications() == [], output
        assert "switched off in the preferences ('Start Splash')" in output, output
    finally:
        scene.close()


def test_preference_on_and_unreadable_database_show_the_window(tmp_path):
    for name, value in (('lower', 'true'), ('upper', 'TRUE ')):
        scene = Scene(tmp_path / name)
        scene.preference(value)
        scene.process(KEYMAPPER_CMDLINE, INPUT_FDS)
        try:
            scene.start()
            status, output = scene.finish()
            assert scene.words() == ['ready'], (value, output)
        finally:
            scene.close()
    scene = Scene(tmp_path / 'damaged')
    os.makedirs(os.path.join(scene.home, '.config', 'toshy'))
    with open(os.path.join(scene.home, '.config', 'toshy', 'toshy_user_preferences.sqlite'),
              'wb') as db_file:
        db_file.write(b'not a database at all\x00\x91')
    scene.process(KEYMAPPER_CMDLINE, INPUT_FDS)
    try:
        scene.start()
        status, output = scene.finish()
        assert scene.words() == ['ready'], output
    finally:
        scene.close()


def test_no_window_possible_uses_notifications(tmp_path):
    bus = None
    # No display at all, and a window program without a toolkit (status 5).
    for name, display, plan in (('no-display', False, None), ('no-toolkit', True, {'exit': 5})):
        scene = Scene(tmp_path / name, window_plan=plan, display=display)
        bus = os.path.join(scene.root, 'bus-socket')
        scene.env['DBUS_SESSION_BUS_ADDRESS'] = f'unix:path={bus}'
        scene.process(KEYMAPPER_CMDLINE, VIRTUAL_FDS)
        try:
            scene.start()
            scene.wait_for(lambda: scene.notifications(), 'a notification')
            scene.process(KEYMAPPER_CMDLINE, INPUT_FDS)
            status, output = scene.finish()
            calls = scene.notifications()
            assert [call[-1] for call in calls] == [NOTICE.TEXT_STARTING, NOTICE.TEXT_READY], \
                (name, calls, output)
            assert '--print-id' in calls[0] and '--replace-id=73' in calls[1], (name, calls)
            assert output.count("showing 'starting' in a notification.") == 1, output
            assert output.count("showing 'ready' in a notification.") == 1, output
            assert scene.words() == [], (name, output)
            if display:
                assert len(scene.window_log()) == 1, (name, output)
            else:
                assert scene.window_log() == [], (name, output)
                assert 'no splash window' in output, output
        finally:
            scene.close()
    # No session bus either: no notice at all, and the log says so.
    scene = Scene(tmp_path / 'no-bus', display=False)
    del scene.env['DBUS_SESSION_BUS_ADDRESS']
    scene.process(KEYMAPPER_CMDLINE, INPUT_FDS)
    try:
        scene.start()
        status, output = scene.finish()
        assert status == 0 and scene.notifications() == [], output
        assert "no notification either ('starting'): no session bus." in output, output
    finally:
        scene.close()


def test_a_window_never_shown_gives_the_outcome_in_a_notification(tmp_path):
    scene = Scene(tmp_path, window_plan={'shown_after': None})
    # The outcome's deadline is its show time and a spare; the spare is cut to 1 s here.
    runner_copy = os.path.join(scene.scripts, 'toshy-config-start-notice.py')
    with open(runner_copy, encoding='utf-8') as runner_file:
        text = runner_file.read()
    assert text.count('\nOUTCOME_SPARE_SECS = 20\n') == 1
    with open(runner_copy, 'w', encoding='utf-8') as runner_file:
        runner_file.write(text.replace('\nOUTCOME_SPARE_SECS = 20\n',
                                       '\nOUTCOME_SPARE_SECS = 1\n'))
    scene.process(KEYMAPPER_CMDLINE, INPUT_FDS)
    try:
        scene.start()
        status, output = scene.finish()
        assert status == 0, output
        assert scene.words() == ['ready'], (scene.words(), output)  # its input was closed
        assert 'did not close by itself in 3 s; stopping it.' in output, output
        calls = scene.notifications()
        assert [call[-1] for call in calls] == [NOTICE.TEXT_READY], (calls, output)
        assert output.count("the splash window was never shown; using notifications "
                            "instead.") == 1, output
        assert output.count("showing 'ready' in a notification.") == 1, output
    finally:
        scene.close()


def test_session_type_from_the_display_variables(tmp_path):
    for name, session_type, display_var, expected in (
            ('missing', None, ('DISPLAY', ':0'), 'x11'),
            ('tty', 'tty', ('DISPLAY', ':1.0'), 'x11'),
            ('empty', '', ('WAYLAND_DISPLAY', 'wayland-1'), 'wayland'),
            ('wayland', 'wayland', ('WAYLAND_DISPLAY', 'wayland-0'), 'wayland')):
        scene = Scene(tmp_path / name, display=False, session_type=session_type)
        scene.env[display_var[0]] = display_var[1]
        scene.process(KEYMAPPER_CMDLINE, INPUT_FDS)
        try:
            scene.start()
            status, output = scene.finish()
            assert scene.window_log()[0]['session_type'] == expected, (name, output)
            assert scene.words() == ['ready'], (name, output)
        finally:
            scene.close()


def test_sigterm_closes_the_window(tmp_path):
    scene = Scene(tmp_path)
    scene.process(KEYMAPPER_CMDLINE, VIRTUAL_FDS)
    scene.devices(DEVICES_WITHOUT_VIRTUAL)
    try:
        scene.start()
        scene.wait_for(lambda: any(entry.get('shown') for entry in scene.window_log()),
                       'the window')
        scene.handle.send_signal(signal.SIGTERM)
        status, output = scene.finish(limit=10)
        assert status == 0, output
        assert scene.words() == ['stopped'], (scene.words(), output)
        assert 'stopped; closing the splash.' in output, output
    finally:
        scene.close()


def test_the_texts_are_the_notice_services(tmp_path):
    scene = Scene(tmp_path)
    scene.process(KEYMAPPER_CMDLINE, INPUT_FDS)
    try:
        scene.start()
        scene.finish()
        args = scene.window_log()[0]['args']
        assert f'--text-starting={NOTICE.TEXT_STARTING}' in args, args
        assert f'--text-ready={NOTICE.TEXT_READY}' in args, args
        assert f'--text-failed={NOTICE.TEXT_FAILED_CONFIG_ONLY}' in args, args
        assert 'toshy-debug' in NOTICE.TEXT_FAILED_CONFIG_ONLY
    finally:
        scene.close()


def test_bad_arguments_and_a_missing_notice_module_end_quietly(tmp_path):
    scene = Scene(tmp_path)
    for args in (('--pid=0',), ('--pid=12a',), ('--pid',), ('--pid=4', '--colour=red'),
                 ('--limit=3',), ('--pid=4', '--limit=0'), ('--pid=4', '--limit=601')):
        scene.start(args=args)
        status, output = scene.finish(limit=10)
        assert status == 2 and 'usage:' in output, (args, output)
    spec = importlib.util.spec_from_file_location('runner_for_arguments', RUNNER_PATH)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    for limit, expected in (('0', None), ('1', (4, 1)), ('600', (4, 600)), ('601', None),
                            ('0600', (4, 600)), ('-5', None), ('', None)):
        assert runner.parse_args(['--pid=4', f'--limit={limit}']) == expected, limit
    assert runner.parse_args(['--pid=4']) == (4, None)
    os.remove(os.path.join(scene.scripts, 'toshy-start-notice.py'))
    scene.start()
    status, output = scene.finish(limit=10)
    assert status == 1 and 'could not be loaded' in output and scene.window_log() == [], output


def test_process_identity_reads_the_stat_line(tmp_path):
    spec = importlib.util.spec_from_file_location('runner_for_test', RUNNER_PATH)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    folder = tmp_path / '6620'
    folder.mkdir()
    for text, expected in ((stat_line(6620), ('4410923', 'S')),
                           (stat_line(6620, 'Z', '88'), ('88', 'Z')),
                           ('6620 (no closing parenthesis S 1 2\n', None),
                           ('6620 (short) R 1 2 3\n', None),
                           ('', None)):
        (folder / 'stat').write_text(text)
        assert runner.process_identity(str(tmp_path), 6620) == expected, text
    assert runner.process_identity(str(tmp_path), 6621) is None


def test_wording_by_machine_with_the_config_only_failure_text(tmp_path):
    # An ordinary machine and a Steam Deck (both of its products): the service's wording for
    # "starting" and "ready", the 'toshy-debug' text for "did not start", in the window.
    for name, machine, starting, ready in (
            ('laptop', ('LENOVO', '21AH00BXUS'), NOTICE.TEXT_STARTING, NOTICE.TEXT_READY),
            ('deck', ('Valve', 'Jupiter'), NOTICE.TEXT_STARTING_HANDHELD,
             NOTICE.TEXT_READY_HANDHELD),
            ('deck-oled', ('Valve', 'Galileo'), NOTICE.TEXT_STARTING_HANDHELD,
             NOTICE.TEXT_READY_HANDHELD)):
        scene = Scene(tmp_path / name)
        scene.with_machine(*machine)
        scene.process(KEYMAPPER_CMDLINE, VIRTUAL_FDS)
        try:
            scene.start('--limit=40')
            scene.wait_for(lambda: any(entry.get('shown') for entry in scene.window_log()),
                           'the window')
            scene.gone()
            status, output = scene.finish()
            args = scene.window_log()[0]['args']
            assert f'--text-starting={starting}' in args, (name, args)
            assert f'--text-ready={ready}' in args, (name, args)
            assert f'--text-failed={NOTICE.TEXT_FAILED_CONFIG_ONLY}' in args, (name, args)
            assert scene.words() == ['failed'], (name, output)
        finally:
            scene.close()


def test_the_override_leaves_the_module_tables_alone(tmp_path):
    spec = importlib.util.spec_from_file_location('runner_for_tables', RUNNER_PATH)
    runner_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner_module)
    for name, machine, ready in (('laptop', ('Dell Inc.', 'XPS 13 9310'), 'TEXT_READY'),
                                 ('deck', ('Valve', 'Galileo'), 'TEXT_READY_HANDHELD')):
        dmi = tmp_path / name
        dmi.mkdir()
        (dmi / 'sys_vendor').write_text(machine[0] + '\n')
        (dmi / 'product_name').write_text(machine[1] + '\n')
        notice = runner_module.load_notice(SCRIPTS_DIR)
        tables = (dict(notice.TEXTS), notice.TEXT_FAILED)
        runner = runner_module.Runner(notice, KEYMAPPER_PID, environ={'HOME': str(tmp_path)},
                                      scripts_dir=SCRIPTS_DIR, proc_dir=str(tmp_path),
                                      dmi_root=str(dmi))
        assert runner.service.texts['failed'] == notice.TEXT_FAILED_CONFIG_ONLY, name
        assert runner.service.texts['ready'] == getattr(notice, ready), name
        assert (dict(notice.TEXTS), notice.TEXT_FAILED) == tables, name
        assert notice.TEXTS['failed'] == NOTICE.TEXT_FAILED, name
        assert notice.choose_texts(str(dmi))['failed'] == NOTICE.TEXT_FAILED, name

# End of File #
