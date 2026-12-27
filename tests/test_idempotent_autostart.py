#!/usr/bin/env python3
"""
tests/test_idempotent_autostart.py

'toshy-idempotent-autostart' ('scripts/bin/toshy-idempotent-autostart.sh'), the login autostart on
systems without systemd, and a keymapper that is already running. The script runs for real in a
scratch home, with the init system's name read from a scratch file, a stand-in 'pgrep' that names
the test's own processes, and a recording 'toshy-config-start'. The environments compared are the
real ones of those processes.

  - A keymapper of this login session is left alone, and so is one that cannot be told apart.
  - One from an earlier session of the same user is replaced by a new start.
  - With systemd nothing is started or looked at.
"""
__version__ = '20261226'

import os
import sys
import subprocess

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

SCRIPT_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'bin', 'toshy-idempotent-autostart.sh')
RUNNING = 'already running'
LEFT_OVER = 'left over from an earlier login session'
NONE_FOUND = 'No Toshy keymapper process found'

BUS, SESSION = 'DBUS_SESSION_BUS_ADDRESS', 'XDG_SESSION_ID'
FIXED_BUS = 'unix:path=/run/user/1000/bus'
NOW = {BUS: 'unix:path=/tmp/dbus-now,guid=46a2', SESSION: '7', 'DISPLAY': ':0'}


@pytest.fixture
def login(tmp_path):
    """Run the script as a login with 'env', with a process for each environment in 'keymappers'"""
    processes = []

    def write(name, text):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o755)
        return str(path)

    def run(env, *keymappers, init_name='runit', gone_pids=()):
        for keymapper_env in keymappers:
            processes.append(subprocess.Popen(['/bin/sleep', '60'], env=keymapper_env))
        pids = [process.pid for process in processes] + list(gone_pids)
        write('bin/pgrep', '#!/bin/sh\n' + ''.join(f'echo {pid}\n' for pid in pids)
              + f'exit {0 if pids else 1}\n')
        write('home/.local/bin/toshy-config-start', '#!/bin/sh\necho START\n')
        with open(SCRIPT_PATH, encoding='utf-8') as script_file:
            text = script_file.read()
        assert text.count('/proc/1/comm') == 2
        comm_path = write('init-comm', f'{init_name}\n')
        script = write('autostart.sh', text.replace('/proc/1/comm', comm_path))
        result = subprocess.run(
            ['/bin/bash', script], stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=30, env=dict(env, HOME=str(tmp_path / 'home'), USER='toshytester',
                                 PATH=f'{tmp_path}/bin:/usr/bin:/bin'))
        assert result.returncode == 0 and result.stderr == '', result
        return result.stdout
    yield run
    for process in processes:
        process.kill()
        process.wait()


def without(name):
    return {key: value for key, value in NOW.items() if key != name}


def test_no_keymapper_is_a_plain_start(login):
    output = login(NOW)
    assert NONE_FOUND in output and output.endswith('START\n'), output


@pytest.mark.parametrize('env, keymapper_env', [
    (NOW, NOW),
    (NOW, dict(NOW, DISPLAY=':0.0')),
    (NOW, dict(NOW, **{BUS: 'unix:path=/tmp/dbus-now'})),
    (NOW, {'DISPLAY': ':1'}),
    (NOW, dict(NOW, **{BUS: '', SESSION: ''})),
    ({'DISPLAY': ':0'}, dict(NOW, DISPLAY=':1')),
    (without(BUS), without(SESSION)),
    ({BUS: FIXED_BUS, SESSION: '22'}, NOW)],
    ids=['same', 'display-spelling', 'no-guid', 'keymapper-has-neither', 'keymapper-has-empty',
         'login-has-neither', 'nothing-in-common', 'ssh-shell'])
def test_a_keymapper_not_surely_from_another_session_is_left_alone(login, env, keymapper_env):
    output = login(env, keymapper_env)
    assert RUNNING in output and 'START' not in output, output


@pytest.mark.parametrize('env, keymapper_env', [
    (NOW, dict(NOW, **{BUS: 'unix:path=/tmp/dbus-earlier,guid=46a2'})),
    (dict(NOW, **{BUS: FIXED_BUS}), dict(NOW, **{BUS: FIXED_BUS, SESSION: '3'})),
    (without(BUS), dict(NOW, **{SESSION: '3'})),
    ({BUS: FIXED_BUS, SESSION: '7', 'WAYLAND_DISPLAY': 'wayland-0'}, dict(NOW, **{SESSION: '3'})),
    (without(SESSION), dict(NOW, **{BUS: 'unix:abstract=/tmp/dbus-earlier'}))],
    ids=['bus', 'fixed-bus-other-id', 'only-id', 'wayland', 'only-bus'])
def test_a_keymapper_from_an_earlier_session_is_replaced(login, env, keymapper_env):
    output = login(env, keymapper_env)
    assert LEFT_OVER in output and output.endswith('START\n'), output


def test_one_keymapper_of_this_session_among_others_is_enough(login):
    earlier = dict(NOW, **{BUS: 'unix:path=/tmp/dbus-earlier'})
    output = login(NOW, earlier, NOW, dict(earlier, **{SESSION: '2'}))
    assert RUNNING in output and 'START' not in output, output


def test_an_environment_that_cannot_be_read_is_left_alone(login):
    # No process has an id past the kernel's limit
    output = login(NOW, gone_pids=[4194305])
    assert RUNNING in output and 'START' not in output, output


def test_with_systemd_nothing_happens(login):
    output = login(NOW, dict(NOW, **{BUS: 'unix:path=/tmp/dbus-earlier'}), init_name='systemd')
    assert 'START' not in output and LEFT_OVER not in output, output


# End of file #
