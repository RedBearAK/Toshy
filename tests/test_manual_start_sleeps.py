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
  - 'toshy-services-start' and 'toshy-services-restart' run their stops and starts in their
    order without a 'sleep' (0.6 s of pauses each before), and read the config service's
    queued job and 'is-active' for the end message after the last start. The key check tool
    starts the keymapper right after the companions (1 s before);
  - 'toshy-services-enable' and '-disable', 'toshy-systemd-setup' and '-remove' run their
    'systemctl' calls without pauses between them (3.5 s each in enable and disable, 4 s in
    the setup, and about 3.5 s in the remove script, which the setup runs first); the setup
    keeps the pauses of its status display, which give the services a moment so that a quick
    failure shows in the status printed last.

The order checks read each 'systemctl' call as its verb and unit, with options such as
'--no-block' left out, so they hold whether a call waits for its job or not. Which starts
carry '--no-block' is checked apart, by verb and unit, with a stand-in for the session
environment gate's look ('tshysvc-session-env --before-start') that says the session is
fully ready (status 0: every start waits for its job) or not yet (status 1: every start
but the session monitor's is queued without waiting), and with no look script at all (an
install from before the gate: plain starts).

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

STOP_ORDER = ('toshy-session-monitor.service',
              'toshy-cosmic-dbus.service', 'toshy-polo-dbus.service',
              'toshy-kwin-dbus.service', 'toshy-wlroots-dbus.service',
              'toshy-config.service', 'toshy-start-notice.service')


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
                                          'toshy-config-start', 'toshy-systemd-remove'):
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


def systemctl_steps(calls, verbs):
    """The 'systemctl' calls whose verb is in 'verbs', each as (verb, unit...), in order.
    Options ('--user', '--no-block', '--quiet') are left out, so a call that a later change
    makes non-blocking still reads as the same step."""
    steps = []
    for call in named(calls, 'systemctl'):
        words = [word for word in call[1:] if not word.startswith('-')]
        if words and words[0] in verbs:
            steps.append(tuple(words))
    return steps


def unblocked_steps(calls, verb):
    """The units of the 'systemctl' calls with 'verb' that carry '--no-block', in order."""
    steps = []
    for call in named(calls, 'systemctl'):
        words = [word for word in call[1:] if not word.startswith('-')]
        if words and words[0] == verb and '--no-block' in call:
            steps.extend(words[1:])
    return steps



def start_call(calls, unit):
    """The one 'systemctl' call that starts 'unit', whatever options it carries."""
    found = [call for call in named(calls, 'systemctl')
             if [word for word in call[1:] if not word.startswith('-')] == ['start', unit]]
    assert len(found) == 1, (unit, calls)
    return found[0]


COMPANION_UNITS = ('toshy-cosmic-dbus.service', 'toshy-polo-dbus.service',
                   'toshy-kwin-dbus.service', 'toshy-wlroots-dbus.service')
CONFIG_UNIT = 'toshy-config.service'
SESSMON_UNIT = 'toshy-session-monitor.service'
GATE_UNIT = 'toshy-session-env.service'

# The gate's look: None for an install from before the gate (no script), else its status.
LOOK_STATUSES = [None, 0, 1]


def put_look(scratch, status):
    """A stand-in for the session environment gate's look that exits with 'status' (the
    scripts start with '--no-block' unless it is 0); none at all for None."""
    if status is not None:
        write_program(os.path.join(scratch.toshy, 'scripts', 'tshysvc-session-env'),
                      f'#!/bin/sh\nexit {status}\n')


def expected_unblocked(status, units):
    """The units started with '--no-block' for a look 'status': all but the session
    monitor when the look says the session is not fully ready."""
    if status in (None, 0):
        return []
    return [unit for unit in units if unit != SESSMON_UNIT]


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


@pytest.mark.parametrize('look_status', LOOK_STATUSES)
def test_services_start_starts_each_unit_in_order_without_pauses(tmp_path, look_status):
    scratch = Scratch(tmp_path)
    put_look(scratch, look_status)
    result = scratch.run('toshy-services-start.sh')
    assert result.returncode == 0, (result.stdout, result.stderr)
    calls = scratch.calls()
    started = COMPANION_UNITS + (CONFIG_UNIT, SESSMON_UNIT)
    assert systemctl_steps(calls, {'start', 'stop', 'reset-failed'}) == (
        [('reset-failed',) + COMPANION_UNITS]
        + [('start', unit) for unit in started]), calls
    assert unblocked_steps(calls, 'start') == expected_unblocked(look_status, started), calls
    # The end message reads the config service's queued job and then its state after the
    # last start, with no pause anywhere.
    last_start = calls.index(start_call(calls, SESSMON_UNIT))
    job_read = calls.index(['systemctl', '--user', 'list-jobs', '--full', '--no-legend',
                            '--no-pager', CONFIG_UNIT])
    state_read = calls.index(['systemctl', '--user', 'is-active', CONFIG_UNIT])
    assert last_start < job_read < state_read, calls
    assert named(calls, 'sleep') == [], calls
    assert 'Toshy systemd services started.' in result.stdout, result.stdout


@pytest.mark.parametrize('look_status', LOOK_STATUSES)
def test_services_restart_keeps_its_order_without_pauses(tmp_path, look_status):
    scratch = Scratch(tmp_path)
    put_look(scratch, look_status)
    result = scratch.run('toshy-services-restart.sh')
    assert result.returncode == 0, (result.stdout, result.stderr)
    calls = scratch.calls()
    # Every stop comes first: the session monitor (so that it does not start the config
    # service again), the config service, the companions, then the session environment gate,
    # after every unit that waits behind it. The companions' failed state is reset, and the
    # starts follow with no pause after the reset.
    started = COMPANION_UNITS + (CONFIG_UNIT, SESSMON_UNIT)
    assert systemctl_steps(calls, {'start', 'stop', 'restart', 'daemon-reload',
                                   'reset-failed'}) == (
        [('daemon-reload',), ('stop', SESSMON_UNIT), ('stop', CONFIG_UNIT)]
        + [('stop', unit) for unit in COMPANION_UNITS]
        + [('stop', GATE_UNIT), ('reset-failed',) + COMPANION_UNITS]
        + [('start', unit) for unit in started]), calls
    # Each stop waits for its job: none carries '--no-block'.
    assert unblocked_steps(calls, 'stop') == [], calls
    assert unblocked_steps(calls, 'start') == expected_unblocked(look_status, started), calls
    # The end message reads the config service's queued job and then its state after the
    # last start, with no pause anywhere.
    last_start = calls.index(start_call(calls, SESSMON_UNIT))
    job_read = calls.index(['systemctl', '--user', 'list-jobs', '--full', '--no-legend',
                            '--no-pager', CONFIG_UNIT])
    state_read = calls.index(['systemctl', '--user', 'is-active', CONFIG_UNIT])
    assert last_start < job_read < state_read, calls
    assert named(calls, 'sleep') == [], calls
    assert 'Toshy systemd services restarted.' in result.stdout, result.stdout


@pytest.mark.parametrize('script_name, verb', [
    ('toshy-services-enable.sh', 'reenable'),
    ('toshy-services-disable.sh', 'disable'),
])
def test_services_enable_and_disable_run_without_pauses(tmp_path, script_name, verb):
    scratch = Scratch(tmp_path)
    result = scratch.run(script_name)
    assert result.returncode == 0, (result.stdout, result.stderr)
    calls = scratch.calls()
    assert systemctl_steps(calls, {verb}) == (
        [(verb, unit) for unit in COMPANION_UNITS + (CONFIG_UNIT, SESSMON_UNIT)]), calls
    assert named(calls, 'sleep') == [], calls


@pytest.mark.parametrize('look_status', LOOK_STATUSES)
def test_systemd_setup_starts_without_pauses_and_keeps_the_status_pauses(tmp_path,
                                                                          look_status):
    scratch = Scratch(tmp_path)
    put_look(scratch, look_status)
    units = COMPANION_UNITS + (CONFIG_UNIT, SESSMON_UNIT, 'toshy-start-notice.service',
                               GATE_UNIT)
    for unit in units:
        write_program(os.path.join(scratch.toshy, 'systemd-user-service-units', unit),
                      '[Unit]\n', executable=False)
    write_program(os.path.join(scratch.toshy, 'desktop', 'Toshy_Import_Vars.desktop'),
                  '[Desktop Entry]\n', executable=False)
    result = scratch.run('toshy-systemd-setup.sh')
    assert result.returncode == 0, (result.stdout, result.stderr)
    calls = scratch.calls()
    # The old units are stopped and removed first, before anything is copied or started.
    assert named(calls, 'toshy-systemd-remove') == [['toshy-systemd-remove']], calls
    assert calls.index(['toshy-systemd-remove']) < calls.index(
        ['systemctl', '--user', 'daemon-reload']), calls
    for unit in units:
        assert os.path.isfile(os.path.join(scratch.home, '.config', 'systemd', 'user', unit))
    started = COMPANION_UNITS + (CONFIG_UNIT, SESSMON_UNIT)
    shown = COMPANION_UNITS + (SESSMON_UNIT, CONFIG_UNIT)
    expected = [('daemon-reload',)]
    for unit in started:
        expected += [('reenable', unit), ('start', unit)]
    expected += [('status', unit) for unit in shown]
    assert systemctl_steps(calls, {'daemon-reload', 'reenable', 'start', 'status'}) == \
        expected, calls
    assert unblocked_steps(calls, 'start') == expected_unblocked(look_status, started), calls
    first_status = calls.index(['systemctl', '--user', 'status', shown[0]])
    assert named(calls[:first_status], 'sleep') == [], calls
    # The status display keeps a pause after each status (six), so a service that fails
    # quickly shows it in the status printed after it.
    assert named(calls[first_status:], 'sleep') == [['sleep', '0.5']] * 6, calls


def test_systemd_remove_stops_and_disables_without_pauses(tmp_path):
    scratch = Scratch(tmp_path)
    # The Polo unit is left out: a unit without a file is skipped, but its failure is still
    # reset at the end.
    names = (SESSMON_UNIT,) + COMPANION_UNITS[:2] + ('toshy-kde-dbus.service',) + (
        COMPANION_UNITS[2:] + (CONFIG_UNIT,))
    units = tuple(unit for unit in names if unit != 'toshy-polo-dbus.service')
    user_units = os.path.join(scratch.home, '.config', 'systemd', 'user')
    for unit in units + ('toshy-start-notice.service', GATE_UNIT):
        write_program(os.path.join(user_units, unit), '[Unit]\n', executable=False)
    result = scratch.run('toshy-systemd-remove.sh')
    assert result.returncode == 0, (result.stdout, result.stderr)
    calls = scratch.calls()
    expected = []
    for unit in units:
        expected += [('stop', unit), ('is-enabled', unit), ('disable', unit)]
    expected += [('stop', 'toshy-start-notice.service'), ('stop', GATE_UNIT),
                 ('daemon-reload',)]
    expected += [('reset-failed', unit)
                 for unit in names + ('toshy-start-notice.service', GATE_UNIT)]
    assert systemctl_steps(calls, {'is-active', 'stop', 'is-enabled', 'disable',
                                   'daemon-reload', 'reset-failed'}) == expected, calls
    assert unblocked_steps(calls, 'stop') == [], calls
    assert named(calls, 'sleep') == [], calls
    assert os.listdir(user_units) == [], os.listdir(user_units)


def test_keycheck_starts_the_keymapper_right_after_the_companions(monkeypatch):
    from toshy_common import keycheck
    steps = []
    for name in ('stop_toshy_services', 'kill_stale_keymapper_processes',
                 'launch_companion_dbus_services', 'apply_x11_xhost_fix'):
        monkeypatch.setattr(keycheck, name, lambda name=name: steps.append(name))

    def spawn_standin():
        steps.append('spawn_keymapper_child')
        return None     # no keymapper: main() returns 1 right here

    monkeypatch.setattr(keycheck, 'spawn_keymapper_child', spawn_standin)
    # main() sets a SIGTERM handler; the test process keeps its own.
    monkeypatch.setattr(keycheck.signal, 'signal', lambda *args: None)
    monkeypatch.setattr(keycheck.sys, 'argv', ['toshy-keycheck', '-y'])
    import time as time_module
    monkeypatch.setattr(time_module, 'sleep',
                        lambda seconds: steps.append(f'sleep {seconds}'))
    assert keycheck.main() == 1
    assert steps == ['stop_toshy_services', 'kill_stale_keymapper_processes',
                     'launch_companion_dbus_services', 'apply_x11_xhost_fix',
                     'spawn_keymapper_child'], steps

# End of file #
