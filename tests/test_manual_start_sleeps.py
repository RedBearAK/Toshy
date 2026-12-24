#!/usr/bin/env python3
"""
tests/test_manual_start_sleeps.py

The manual start and stop scripts run without the fixed pauses that a measurement showed to
be dead weight (a quiet KDE guest with 2 vCPUs, about 50 starts with each pause removed:
plain, Alt held through the restart, a companion just restarted, after a stop, double
starts; remaps and stuck keys checked each time):

  - 'toshy-services-stop' stops its seven units in order and then the session environment
    gate, each with a plain 'systemctl --user stop' (which waits for the stop job), and no
    'sleep' (before the gate's stop was added, seven 'sleep 0.1' were 0.7 s of its about 1 s);
  - 'toshy-config-start' and 'toshy-config-start-verbose' stop the services and any keymapper,
    start the four companion services and the keymapper, and do not sleep (2 s and 1 s
    before): the keymapper (1.32.4) asks again for its window context service every 0.25 s
    at first, which the pause stood in for;
  - 'toshy-config-restart' runs the stop and then the start without a pause (0.5 s before):
    the start stops everything again itself;
  - the COSMIC, Polo and wlroots launchers stop an old instance and start the new one without
    a pause (0.5 s before): the services ask for their bus name with queueing allowed, so a
    new instance waits in the bus's queue for the old owner. The KWin launcher keeps its
    pause before it starts the KWin script setup, which asks the bus name whether the service
    already holds a window and must not get its answer from the old instance.

Each script runs for real with '/bin/bash' in a scratch folder: a scratch home, and stand-ins
first on PATH for 'systemctl', 'ps', 'pkill', 'xhost', 'sleep' and the Python runtime, and in
the scratch home for the commands the scripts call. Every stand-in only appends its name and
arguments to a log in the scratch folder. Nothing outside it is started, stopped or written.
"""
__version__ = '20261224'

import os
import sys
import json
import time
import subprocess

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(TESTS_DIR)
SCRIPTS_BIN = os.path.join(REPO_DIR, 'scripts', 'bin')

# Appends one JSON line: the stand-in's name, then its arguments.
RECORDER = '''#!{python}
import os, sys, json
with open({log!r}, 'a', encoding='utf-8') as log_file:
    log_file.write(json.dumps([os.path.basename(sys.argv[0])] + sys.argv[1:]) + '\\n')
'''

# 'ps -p 1 -o comm=' in the stop script: the init system is systemd.
PS_STANDIN = '#!/bin/sh\necho systemd\n'

# The runtime helper the scripts source: the stand-in interpreter and keymapper come first.
RUNTIME_ENV = '''# stand-in for the runtime helper (sourced)
export TOSHY_PYTHON="{python_standin}"
export PATH="{keymapper_bin}:$PATH"
'''

COMPANION_COMMANDS = ('toshy-kwin-dbus-service', 'toshy-cosmic-dbus-service',
                      'toshy-polo-dbus-service', 'toshy-wlroots-dbus-service')

STOP_ORDER = ('toshy-cosmic-dbus.service', 'toshy-polo-dbus.service',
              'toshy-kwin-dbus.service', 'toshy-wlroots-dbus.service',
              'toshy-session-monitor.service', 'toshy-config.service',
              'toshy-start-notice.service')


def write_program(path, text, executable=True):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as out_file:
        out_file.write(text)
    if executable:
        os.chmod(path, 0o755)


class Scratch:
    """A scratch home with recording stand-ins, and runs of one script in it."""

    def __init__(self, root):
        self.root = str(root)
        self.home = os.path.join(self.root, 'home')
        self.bin = os.path.join(self.root, 'bin')
        self.keymapper_bin = os.path.join(self.root, 'keymapper-bin')
        self.log = os.path.join(self.root, 'calls.log')
        self.local_bin = os.path.join(self.home, '.local', 'bin')
        self.toshy = os.path.join(self.home, '.config', 'toshy')
        recorder = RECORDER.format(python=sys.executable, log=self.log)
        for name in ('systemctl', 'pkill', 'xhost', 'sleep'):
            write_program(os.path.join(self.bin, name), recorder)
        write_program(os.path.join(self.bin, 'ps'), PS_STANDIN)
        python_standin = os.path.join(self.root, 'runtime-bin', 'python-standin')
        write_program(python_standin, recorder)
        write_program(os.path.join(self.keymapper_bin, 'xwaykeyz'), recorder)
        for name in COMPANION_COMMANDS + ('toshy-services-stop', 'toshy-config-stop',
                                          'toshy-config-start'):
            write_program(os.path.join(self.local_bin, name), recorder)
        write_program(os.path.join(self.toshy, 'scripts', 'toshy-runtime-env.sh'),
                      RUNTIME_ENV.format(python_standin=python_standin,
                                         keymapper_bin=self.keymapper_bin),
                      executable=False)
        self.env = {'PATH': f'{self.bin}:/usr/bin:/bin', 'HOME': self.home,
                    'USER': 'toshytester', 'LANG': 'C.UTF-8',
                    'XDG_SESSION_TYPE': 'wayland',
                    'DBUS_SESSION_BUS_ADDRESS': f'unix:path={self.root}/no-bus'}

    def run(self, script_name):
        result = subprocess.run(['/bin/bash', os.path.join(SCRIPTS_BIN, script_name)],
                                env=self.env, cwd=self.root, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=30)
        return result

    def calls(self):
        try:
            with open(self.log, encoding='utf-8') as log_file:
                return [json.loads(line) for line in log_file if line.strip()]
        except FileNotFoundError:
            return []

    def wait_for_calls(self, names, limit=15):
        """Wait until each command in 'names' has been called (the scripts start some in
        the background); the calls at the end."""
        deadline = time.monotonic() + limit
        while True:
            calls = self.calls()
            missing = set(names) - {call[0] for call in calls}
            if not missing:
                return calls
            assert time.monotonic() < deadline, \
                f'not called within {limit} s: {sorted(missing)}; calls: {calls}'
            time.sleep(0.05)


def named(calls, name):
    return [call for call in calls if call[0] == name]


def test_services_stop_stops_each_unit_in_order_without_pauses(tmp_path):
    scratch = Scratch(tmp_path)
    result = scratch.run('toshy-services-stop.sh')
    assert result.returncode == 0, (result.stdout, result.stderr)
    calls = scratch.calls()
    # A plain 'stop' waits for the unit's processes to end (no '--no-block'); that is why no
    # pause is needed between the stops. The session environment gate goes last, after every
    # unit that waits behind it.
    assert named(calls, 'systemctl') == (
        [['systemctl', '--user', 'list-unit-files']]
        + [['systemctl', '--user', 'stop', unit]
           for unit in STOP_ORDER + ('toshy-session-env.service',)]), calls
    assert named(calls, 'sleep') == [], calls
    assert 'Toshy systemd services stopped.' in result.stdout, result.stdout


@pytest.mark.parametrize('script_name, keymapper_args', [
    ('toshy-config-start.sh', ['-w', '-c']),
    ('toshy-config-start-verbose.sh', ['--flush', '-w', '-v', '-c']),
])
def test_config_start_runs_its_sequence_without_a_pause(tmp_path, script_name,
                                                        keymapper_args):
    scratch = Scratch(tmp_path)
    result = scratch.run(script_name)
    assert result.returncode == 0, (result.stdout, result.stderr)
    # The companions are started in the background: wait for the last of them.
    calls = scratch.wait_for_calls(COMPANION_COMMANDS)
    foreground = [call for call in calls if call[0] not in COMPANION_COMMANDS]
    assert foreground[0] == ['toshy-services-stop'], calls
    stops = [call[-1] for call in named(foreground, 'pkill')]
    assert stops[1:] == ['bin/xwaykeyz', 'bin/keyszer', 'bin/xkeysnail'], calls
    assert 'toshy-config-start-notice' in stops[0], calls
    config_path = os.path.join(scratch.toshy, 'toshy_config.py')
    assert foreground[-1] == ['xwaykeyz'] + keymapper_args + [config_path], calls
    assert sorted(call[0] for call in calls if call[0] in COMPANION_COMMANDS) == \
        sorted(COMPANION_COMMANDS), calls
    assert named(calls, 'sleep') == [], calls


def test_config_restart_starts_right_after_the_stop(tmp_path):
    scratch = Scratch(tmp_path)
    result = scratch.run('toshy-config-restart.sh')
    assert result.returncode == 0, (result.stdout, result.stderr)
    calls = scratch.wait_for_calls(['toshy-config-start'])
    assert calls == [['toshy-config-stop'], ['toshy-config-start']], calls


@pytest.mark.parametrize('desktop', ['cosmic', 'polo', 'wlroots'])
def test_companion_launcher_starts_the_service_right_after_the_stop(tmp_path, desktop):
    scratch = Scratch(tmp_path)
    result = scratch.run(f'toshy-{desktop}-dbus-service.sh')
    assert result.returncode == 0, (result.stdout, result.stderr)
    service_file = f'toshy_{desktop}_dbus_service'
    service_path = os.path.join(scratch.toshy, f'{desktop}-dbus-service', f'{service_file}.py')
    assert scratch.calls() == [['pkill', '-f', service_file],
                               ['python-standin', '-u', service_path]], scratch.calls()


def test_kwin_launcher_keeps_its_pause_before_the_script_setup(tmp_path):
    # The KWin script setup asks 'org.toshy.Plasma' whether the service already holds a
    # window; an old instance still owning the name would answer for the new one. Until
    # that is waited for by its condition, the launcher pauses after its stop.
    scratch = Scratch(tmp_path)
    result = scratch.run('toshy-kwin-dbus-service.sh')
    assert result.returncode == 0, (result.stdout, result.stderr)
    setup_path = os.path.join(scratch.toshy, 'kwin-dbus-service', 'toshy_kwin_script_setup.py')
    service_path = os.path.join(scratch.toshy, 'kwin-dbus-service',
                                'toshy_kwin_dbus_service.py')
    calls = scratch.wait_for_calls(['python-standin'])
    deadline = time.monotonic() + 15
    while len(named(calls, 'python-standin')) < 2 and time.monotonic() < deadline:
        time.sleep(0.05)
        calls = scratch.calls()
    assert calls[:2] == [['pkill', '-f', 'toshy_kwin_dbus_service'], ['sleep', '0.5']], calls
    assert sorted(calls[2:]) == sorted([['python-standin', setup_path],
                                        ['python-standin', '-u', service_path]]), calls

# End of file #
