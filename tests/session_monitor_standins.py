#!/usr/bin/env python3
"""
tests/session_monitor_standins.py

Stand-ins for the tests of 'scripts/toshy-session-monitor-no-systemd.py': a scratch session with
real processes. The display server listens on a socket in the scratch folder, the keymapper is a
program named 'xwaykeyz' that only sleeps. The monitor runs for real, started by a small driver
that points its paths into the scratch folder and shortens its times. Nothing here reads the real
session, and only processes started here are signalled.
"""
__version__ = '20261227'

import os
import sys
import json
import time
import signal
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

MONITOR_NAME = 'toshy-session-monitor-no-systemd.py'
MONITOR_PATH = os.path.join(SHIPPED_DIR, 'scripts', MONITOR_NAME)

SERVER = '''import os, sys, time, socket
listener = socket.socket(socket.AF_UNIX)
listener.bind(sys.argv[1])
listener.listen(8)
print('listening', flush=True)
time.sleep(120)
'''

KEYMAPPER = '''import sys, time, signal
if '--stubborn' in sys.argv:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
print('ready', flush=True)
time.sleep(120)
'''

DRIVER = '''import sys, json, importlib.util
path, changes, words = sys.argv[1], json.loads(sys.argv[2]), sys.argv[3:]
spec = importlib.util.spec_from_file_location('session_monitor', path)
monitor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(monitor)
for name, value in changes.items():
    getattr(monitor, name)
    setattr(monitor, name, value)
sys.exit(monitor.main(words))
'''


def wait_until(check, what, limit=15):
    deadline = time.monotonic() + limit
    while not check():
        assert time.monotonic() < deadline, f'not within {limit} s: {what}'
        time.sleep(0.02)


class Session:
    """A scratch login session: a display server, a keymapper and its monitor."""

    def __init__(self, root):
        self.root = str(root)
        self.home = os.path.join(self.root, 'home')
        self.runtime = os.path.join(self.root, 'run')
        self.x11 = os.path.join(self.root, 'x11')
        for folder in (self.home, self.runtime, self.x11, os.path.join(self.root, 'bin')):
            os.makedirs(folder)
        self.log_path = os.path.join(self.home, '.local', 'state', 'toshy', 'session-monitor.log')
        self.init_name = self.write('init-name', 'runit\n')
        self.env = {'PATH': '/usr/bin:/bin', 'HOME': self.home, 'USER': 'toshytester',
                    'LANG': 'C.UTF-8', 'XDG_RUNTIME_DIR': self.runtime, 'WAYLAND_DISPLAY': 'wayland-0'}
        self.changes = {'SYSTEMD_RUN_DIR': os.path.join(self.root, 'no-systemd'),
                        'INIT_NAME_PATH': self.init_name, 'X11_SOCKET_DIR': self.x11,
                        'TERM_WAIT_SECS': 1, 'IDENTITY_LOOKS': 2,
                        # A real file has no events, so the monitor looks often here
                        'ACTIVE_SCREEN_PATH': os.path.join(self.root, 'active-screen'),
                        'LOOK_AGAIN_SECS': 0.05, 'AWAY_SECS': 0.3, 'BACK_SECS': 0.5}
        self.running = []

    def write(self, name, text):
        path = os.path.join(self.root, name)
        with open(path, 'w', encoding='utf-8') as out_file:
            out_file.write(text)
        return path

    def launch(self, args, first_word=None, **options):
        proc = subprocess.Popen(args, env=self.env, cwd=self.root, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **options)
        self.running.append(proc)
        if first_word:
            line = proc.stdout.readline()
            assert line == first_word + '\n', line + proc.stdout.read()
        return proc

    def display_server(self, path=None, name='compositor', *more_words):
        path = path or os.path.join(self.runtime, 'wayland-0')
        return self.launch([name, '-c', SERVER, path, *more_words], 'listening', executable=sys.executable)

    def keymapper(self, *words, name='xwaykeyz'):
        path = self.write(os.path.join('bin', name), KEYMAPPER)
        return self.launch([sys.executable, path, '-w', '-c', 'toshy_config.py', *words], 'ready')

    def monitor(self, keymapper, *more_words):
        return self.launch([sys.executable, '-I', '-B', '-c', DRIVER, MONITOR_PATH,
                            json.dumps(self.changes), f'--pid={keymapper.pid}', *more_words])

    def show_screen(self, name):
        self.write('active-screen', name + '\n')

    def start_command(self, text='#!/bin/sh\n'):
        """A stand-in for 'toshy-config-start' that notes how it was run."""
        folder = os.path.join(self.home, '.local', 'bin')
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, 'toshy-config-start')
        with open(path, 'w', encoding='utf-8') as command_file:
            command_file.write(text + f'echo "$* $TOSHY_SESSION_RETURN $PATH" >> {self.root}/starts\n')
        os.chmod(path, 0o755)
        return path

    def starts(self):
        try:
            with open(os.path.join(self.root, 'starts'), encoding='utf-8') as note:
                return note.read().splitlines()
        except OSError:
            return []

    def log(self):
        try:
            with open(self.log_path, encoding='utf-8') as log_file:
                return log_file.read()
        except OSError:
            return ''

    def wait_for_log(self, text, count=1):
        wait_until(lambda: self.log().count(text) >= count, f'{text!r} in the log: {self.log()}')

    def close(self):
        for proc in self.running:
            if proc.poll() is None:
                proc.send_signal(signal.SIGKILL)
            proc.wait(timeout=5)
            proc.stdout.close()


# End of file #
