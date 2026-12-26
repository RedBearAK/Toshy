#!/usr/bin/env python3
"""
tests/test_runtime_failure_notice.py

The notification of 'scripts/tshysvc-config' when the runtime helper fails (exit 79): with no
usable Python runtime the start notice service cannot run, so the script sends one plain
notification from bash before it exits. The real script is run against stand-ins (a runtime
helper that fails or works, 'systemctl', 'notify-send'), with PATH holding only the stand-ins
and the few tools the script needs before that point, so no real 'notify-send' is found:

  - sent once, with the runtime text, and not again at the next start in the same session
    (the marker in XDG_RUNTIME_DIR); a start with a working runtime removes the marker, so
    the next failure is told again; a send that fails removes it too;
  - not sent without 'notify-send', without a session bus, or when XDG_RUNTIME_DIR is a link;
    the session bus at 'XDG_RUNTIME_DIR/bus' is used when DBUS_SESSION_BUS_ADDRESS is unset;
  - the exit status stays 79 in every case, a hanging 'notify-send' is stopped at its 2 s
    limit, and a send adds no more than a moment to the exit.
"""
__version__ = '20261222'

import os
import sys
import json
import stat
import time
import shutil
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir     # noqa: E402
from tests.runtime_env_standins import folder_lines

SERVICE_SCRIPT = os.path.join(SHIPPED_DIR, 'scripts', 'tshysvc-config')
MARKER_NAME = 'toshy-runtime-failed.notified'
# The tools the script runs before the runtime check (and, with a working runtime, up to the
# keymapper check, which the missing stand-in keymapper ends with status 1).
LINKED_TOOLS = ('timeout', 'head', 'rm')

# 'notify-send': logs its arguments, its bus address and the time; the mode file says 'ok',
# 'fail' or 'hang'.
NOTIFY_STANDIN = r'''#!{python}
import os, sys, json, time
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, 'notify-send.log'), 'a', encoding='utf-8') as log_file:
    log_file.write(json.dumps({{'args': sys.argv[1:], 'time': time.time(),
                               'bus': os.environ.get('DBUS_SESSION_BUS_ADDRESS')}}) + '\n')
mode = open(os.path.join(here, 'notify-mode'), encoding='utf-8').read().strip()
if mode == 'hang':
    time.sleep(60)
sys.exit(1 if mode == 'fail' else 0)
'''

FAILING_HELPER = 'echo "Toshy runtime error: stand-in" >&2\nreturn 1\n'
WORKING_HELPER = folder_lines() + ': working stand-in runtime\n'


def _write(path, text, executable=False):
    with open(path, 'w', encoding='utf-8') as out_file:
        out_file.write(text)
    if executable:
        os.chmod(path, 0o755)


class _Session:
    """A scratch home, runtime folder and tools under 'root'; one session for several starts."""

    def __init__(self, root, notify_mode='ok', bus='address', runtime_link=False):
        self.root = str(root)
        self.home = os.path.join(self.root, 'home')
        self.tools = os.path.join(self.root, 'tools')
        self.runtime = os.path.join(self.root, 'runtime')
        self.scripts = os.path.join(make_program_dir(os.path.join(self.home, '.config', 'toshy')), 'scripts')
        for folder in (self.tools, self.runtime):
            os.makedirs(folder, exist_ok=True)
        for tool_name in LINKED_TOOLS:
            os.symlink(shutil.which(tool_name), os.path.join(self.tools, tool_name))
        _write(os.path.join(self.tools, 'systemctl'), '#!/bin/sh\nexit 0\n', executable=True)
        if notify_mode is not None:
            _write(os.path.join(self.tools, 'notify-send'),
                   NOTIFY_STANDIN.format(python=sys.executable), executable=True)
            _write(os.path.join(self.tools, 'notify-mode'), notify_mode)
        # The marker of an earlier start in this session, so the script does not sleep.
        _write(os.path.join(self.runtime, 'toshy-service-config.start'), '')
        self.runtime_var = self.runtime
        if runtime_link:
            self.runtime_var = os.path.join(self.root, 'runtime-link')
            os.symlink(self.runtime, self.runtime_var)
        self.env = {'HOME': self.home, 'PATH': self.tools, 'XDG_RUNTIME_DIR': self.runtime_var,
                    'XDG_SESSION_TYPE': 'wayland', 'LANG': 'C.UTF-8'}
        if bus == 'address':
            self.env['DBUS_SESSION_BUS_ADDRESS'] = f'unix:path={self.root}/no-bus-here'
        if bus == 'runtime-socket':
            # A socket file (nothing listens; the stand-in never connects).
            os.mknod(os.path.join(self.runtime, 'bus'), stat.S_IFSOCK | 0o600)

    def start(self, runtime_works=False):
        """One run of the real script; returns (status, output, seconds)."""
        _write(os.path.join(self.scripts, 'toshy-runtime-env.sh'),
               WORKING_HELPER if runtime_works else FAILING_HELPER)
        began = time.monotonic()
        proc = subprocess.run([shutil.which('bash'), SERVICE_SCRIPT], env=self.env,
                              cwd=self.root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=60, check=False)
        return (proc.returncode, proc.stdout.decode('utf-8', 'replace'),
                time.monotonic() - began)

    def sends(self):
        try:
            with open(os.path.join(self.tools, 'notify-send.log'), encoding='utf-8') as log_file:
                return [json.loads(line) for line in log_file]
        except FileNotFoundError:
            return []

    def marker_exists(self):
        return os.path.lexists(os.path.join(self.runtime, MARKER_NAME))


def test_a_dead_runtime_is_told_once_per_session(tmp_path):
    session = _Session(tmp_path)
    status, output, _ = session.start()
    assert status == 79 and 'Toshy runtime error: stand-in' in output, output
    sends = session.sends()
    assert len(sends) == 1, (sends, output)
    args = sends[0]['args']
    assert args[-3:-1] == ['--', 'Toshy'], args
    assert 'Python runtime' in args[-1] and "'toshy-reinstall'" in args[-1], args
    assert '--app-name=Toshy' in args, args
    assert sends[0]['bus'] == f'unix:path={session.root}/no-bus-here', sends
    assert 'sent a notification that the Toshy runtime does not start' in output, output
    assert session.marker_exists()
    # The next start in the same session: not again.
    status, output, _ = session.start()
    assert status == 79 and len(session.sends()) == 1, (session.sends(), output)
    assert 'was sent before in this session' in output, output
    # A start with a working runtime removes the marker; the next failure is told again.
    status, output, _ = session.start(runtime_works=True)
    assert status == 1 and 'cannot be loaded until' in output, output
    assert not session.marker_exists(), output
    status, output, _ = session.start()
    assert status == 79 and len(session.sends()) == 2, (session.sends(), output)


def test_a_failed_send_is_tried_again_at_the_next_start(tmp_path):
    session = _Session(tmp_path, notify_mode='fail')
    status, output, _ = session.start()
    assert status == 79 and len(session.sends()) == 1, (session.sends(), output)
    assert 'could not be sent (status 1,' in output, output
    assert not session.marker_exists(), output
    status, output, _ = session.start()
    assert status == 79 and len(session.sends()) == 2, (session.sends(), output)


def test_no_notification_without_what_it_needs(tmp_path):
    cases = (('no-notify-send', dict(notify_mode=None), "no 'notify-send' or 'timeout'"),
             ('no-bus', dict(bus=None), 'no session bus'),
             ('runtime-link', dict(runtime_link=True), 'is not a folder of this user'))
    for label, options, said in cases:
        session = _Session(tmp_path / label, **options)
        status, output, _ = session.start()
        assert status == 79 and said in output, (label, output)
        assert session.sends() == [] and not session.marker_exists(), (label, output)


def test_the_session_bus_in_the_runtime_folder_is_used(tmp_path):
    session = _Session(tmp_path, bus='runtime-socket')
    status, output, _ = session.start()
    sends = session.sends()
    assert status == 79 and len(sends) == 1, (sends, output)
    assert sends[0]['bus'] == f"unix:path={session.runtime}/bus", sends


def test_the_exit_is_not_held_up(tmp_path):
    # Without a bus nothing is sent: the time of the exit as it was.
    quiet = _Session(tmp_path / 'quiet', bus=None)
    quiet_secs = min(quiet.start()[2] for _ in range(3))
    sending_secs = []
    for number in range(3):
        sending = _Session(tmp_path / f'sending-{number}')
        status, output, seconds = sending.start()
        assert status == 79 and len(sending.sends()) == 1, output
        sending_secs.append(seconds)
    assert min(sending_secs) < quiet_secs + 1, (quiet_secs, sending_secs)
    hanging = _Session(tmp_path / 'hanging', notify_mode='hang')
    status, output, seconds = hanging.start()
    assert status == 79 and 'could not be sent (status 124,' in output, output
    assert 1.5 < seconds < 5, seconds

# End of File #
