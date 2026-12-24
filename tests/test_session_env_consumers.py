#!/usr/bin/env python3
"""
tests/test_session_env_consumers.py

What reads the session environment gate, run against stand-ins ('tests/session_env_standins.py':
a 'systemctl' that answers from a table and logs every call, the manager's environment from a
timeline; plus 'sleep' and 'ps' stand-ins) in a folder of the test's own:

  - the config service's first-start pause ('scripts/tshysvc-config', its pause block cut out
    and run alone): skipped only for an active gate that ended with status 0 and a complete
    environment of the script's own; kept for a soft-ready gate, a missing gate, a gate whose
    state cannot be read, and an incomplete own environment;
  - the login kickstart ('scripts/toshy-login-kickstart.sh', run whole): it resets and starts
    only the window context services that are failed (a mix of failed, active, activating and
    inactive ones), names each; it does nothing more while the gate is activating; it restarts
    the services as before when the gate is missing and the session monitor is not running;
    it restarts the config once per login when the keymapper's own environment lacks a session
    variable that the manager has;
  - the start, restart and status commands: one look with the waiter's '--check'; while the
    gate would wait, one line naming what is missing and starts with '--no-block'; when the
    session is ready, or the install has no gate script, the starts as before.
"""
__version__ = '20261223'

import os
import sys
import shutil
import socket
import subprocess

sys.dont_write_bytecode = True

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(TESTS_DIR)
sys.path.insert(0, REPO_DIR)

from tests.session_env_standins import GateWorld, step, WAITER_PATH

CONFIG_SCRIPT = os.path.join(REPO_DIR, 'scripts', 'tshysvc-config')
KICKSTART_SCRIPT = os.path.join(REPO_DIR, 'scripts', 'toshy-login-kickstart.sh')
BIN_DIR = os.path.join(REPO_DIR, 'scripts', 'bin')
GATE_UNIT = 'toshy-session-env.service'
COMPANIONS = ('toshy-kwin-dbus.service', 'toshy-cosmic-dbus.service', 'toshy-polo-dbus.service',
              'toshy-wlroots-dbus.service')

GATE_PROPS_KEY = f'show -p LoadState -p ActiveState -p ExecMainStatus -p Result {GATE_UNIT}'
KDE_ENV = ['XDG_SESSION_TYPE=wayland', 'WAYLAND_DISPLAY=wayland-0', 'XDG_CURRENT_DESKTOP=KDE',
           'DISPLAY=:0']

SLEEP_STANDIN = '#!/bin/sh\necho "$*" >> "$GATE_WORLD/sleep.log"\n'
PS_STANDIN = '#!/bin/sh\necho systemd\n'


def _add_tools(world):
    for name, text in (('sleep', SLEEP_STANDIN), ('ps', PS_STANDIN)):
        tool_path = world.path('bin', name)
        with open(tool_path, 'w', encoding='utf-8') as tool_file:
            tool_file.write(text)
        os.chmod(tool_path, 0o755)


def _sleeps(world):
    log_path = world.path('sleep.log')
    if not os.path.exists(log_path):
        return []
    with open(log_path, encoding='utf-8') as log_file:
        return log_file.read().split()


def _pause_block():
    """The first-start pause of 'tshysvc-config': from the gate's helper to the line before
    the start notice block."""
    with open(CONFIG_SCRIPT, encoding='utf-8') as script_file:
        text = script_file.read()
    start = text.index("# The session environment gate ('toshy-session-env.service', ordered")
    end = text.index("# The start notice ('toshy-start-notice.service'): a splash window")
    return text[start:end]


def _gate_props(load, active, status, result):
    return [f'LoadState={load}\nActiveState={active}\nExecMainStatus={status}\nResult={result}\n', 0]


def test_first_start_pause():
    block = _pause_block()
    full_env = {'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-1',
                'XDG_CURRENT_DESKTOP': 'KDE'}
    cases = [
        ('full ready, own environment complete', _gate_props('loaded', 'active', 0, 'success'),
            full_env, True, 'no first-start pause'),
        ('X11, full ready', _gate_props('loaded', 'active', 0, 'success'),
            {'XDG_SESSION_TYPE': 'x11', 'DISPLAY': ':0', 'DESKTOP_SESSION': 'mate'}, True,
            'no first-start pause'),
        ('soft-ready (status 3)', _gate_props('loaded', 'active', 3, 'success'), full_env, False,
            "status '3'"),
        ('no gate unit (an install from before it)', _gate_props('not-found', 'inactive', 0,
            'success'), full_env, False, "load state 'not-found'"),
        ('gate still from an earlier session, own environment lacks the desktop',
            _gate_props('loaded', 'active', 0, 'success'),
            {'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-1'}, False,
            "own environment is not complete"),
        ('own socket missing', _gate_props('loaded', 'active', 0, 'success'),
            dict(full_env, WAYLAND_DISPLAY='wayland-6'), False, "own environment is not complete"),
        ('hostile state values', ['LoadState=loaded\nActiveState=active;touch x\n'
            'ExecMainStatus=0\nResult=success\n', 0], full_env, False, "'(unreadable)'"),
        ('no answer', ['', 1], full_env, False, 'did not report the session ready'),
    ]
    for label, props, session_env, skipped, expected_text in cases:
        with GateWorld([step(0, [])]) as world:
            _add_tools(world)
            sock_path = world.path('runtime', 'wayland-1')
            sock = socket.socket(socket.AF_UNIX)
            sock.bind(sock_path)
            sock.close()
            world.set_answers({GATE_PROPS_KEY: props})
            env = world.env(dict(session_env), clock=False)
            proc = subprocess.run(['bash', '-c', block], env=env, capture_output=True,
                                  text=True, timeout=60, stdin=subprocess.DEVNULL)
            sleeps = _sleeps(world)
            marker_made = os.path.exists(world.path('runtime', 'toshy-service-config.start'))
        assert proc.returncode == 0, (label, proc.stdout, proc.stderr)
        assert marker_made, label
        assert (sleeps == []) is skipped and (skipped or sleeps == ['3']), (label, sleeps)
        assert expected_text in proc.stdout and proc.stdout.count('\n') == 1, (label, proc.stdout)
    with GateWorld([step(0, [])]) as world:
        _add_tools(world)
        with open(world.path('runtime', 'toshy-service-config.start'), 'w'):
            pass
        proc = subprocess.run(['bash', '-c', block], env=world.env(clock=False),
                              capture_output=True, text=True, timeout=60)
        assert proc.stdout == '' and _sleeps(world) == [] and world.calls() == [], proc.stdout


# The login kickstart.

def _kickstart_world(world, companions, gate_active='active', sessmon='active', config=None,
                     extra=None):
    """Answers for the kickstart: 'companions' maps unit -> (LoadState, ActiveState, Result,
    UnitFileState)."""
    _add_tools(world)
    restart_path = world.path('home', '.local', 'bin', 'toshy-services-restart')
    os.makedirs(os.path.dirname(restart_path))
    with open(restart_path, 'w', encoding='utf-8') as restart_file:
        restart_file.write('#!/bin/sh\necho restart >> "$GATE_WORLD/restart.log"\n')
    os.chmod(restart_path, 0o755)
    answers = {
        'is-enabled toshy-session-monitor.service': ['enabled\n', 0],
        'is-active toshy-session-monitor.service': [f'{sessmon}\n', 0 if sessmon == 'active' else 3],
        f'is-active {GATE_UNIT}': [f'{gate_active}\n', 0 if gate_active == 'active' else 3],
        'show -p ActiveState -p MainPID toshy-config.service':
            config or ['ActiveState=active\nMainPID=0\n', 0],
    }
    for unit, (load, active, result, file_state) in companions.items():
        answers[f'show -p LoadState -p ActiveState -p Result {unit}'] = [
            f'LoadState={load}\nActiveState={active}\nResult={result}\n', 0]
        answers[f'is-active {unit}'] = [f'{active}\n', 0 if active == 'active' else 3]
        answers[f'is-enabled {unit}'] = [f'{file_state}\n', 0 if file_state == 'enabled' else 1]
    answers.update(extra or {})
    world.set_answers(answers)


def _run_kickstart(world, extra_env=None):
    env = world.env(dict({'XDG_SESSION_ID': 'c7'}, **(extra_env or {})), clock=False)
    proc = subprocess.run(['bash', KICKSTART_SCRIPT], env=env, capture_output=True, text=True,
                          timeout=120, stdin=subprocess.DEVNULL)
    restarts = 0
    if os.path.exists(world.path('restart.log')):
        with open(world.path('restart.log'), encoding='utf-8') as log_file:
            restarts = len(log_file.read().split())
    return proc, world.calls(), restarts


def _changing(calls):
    return [call for call in calls if call[:1] in (['reset-failed'], ['start'], ['restart'],
                                                    ['stop'])]


MIXED_COMPANIONS = {
    'toshy-kwin-dbus.service': ('loaded', 'failed', 'exit-code', 'enabled'),
    'toshy-cosmic-dbus.service': ('loaded', 'active', 'success', 'enabled'),
    'toshy-polo-dbus.service': ('loaded', 'activating', 'success', 'enabled'),
    'toshy-wlroots-dbus.service': ('loaded', 'failed', 'start-limit-hit', 'enabled'),
}


def test_kickstart_resets_only_failed_companions():
    with GateWorld([step(0, KDE_ENV)]) as world:
        _kickstart_world(world, MIXED_COMPANIONS)
        proc, calls, restarts = _run_kickstart(world)
    changing = _changing(calls)
    assert changing == [['reset-failed', 'toshy-kwin-dbus.service'],
                        ['start', '--no-block', 'toshy-kwin-dbus.service'],
                        ['reset-failed', 'toshy-wlroots-dbus.service'],
                        ['start', '--no-block', 'toshy-wlroots-dbus.service']], changing
    assert "'toshy-kwin-dbus.service' was left failed before this login (result 'exit-code')" \
        in proc.stdout, proc.stdout
    assert "'toshy-wlroots-dbus.service' was left failed before this login (result " \
        "'start-limit-hit')" in proc.stdout, proc.stdout
    assert 'cosmic' not in proc.stdout and 'polo' not in proc.stdout, proc.stdout
    assert restarts == 0, restarts


def test_kickstart_waits_while_the_gate_activates():
    """The gate activating: the failed companion is still reset first (its start queues behind
    the gate), then one line names the gate and nothing else is done, even with the session
    monitor not running (a restart then would start the config service twice)."""
    companions = dict(MIXED_COMPANIONS)
    companions['toshy-kwin-dbus.service'] = ('loaded', 'inactive', 'success', 'enabled')
    with GateWorld([step(0, ['XDG_SESSION_TYPE=tty'])]) as world:
        _kickstart_world(world, companions, gate_active='activating', sessmon='inactive')
        proc, calls, restarts = _run_kickstart(world)
    assert _changing(calls) == [['reset-failed', 'toshy-wlroots-dbus.service'],
                                ['start', '--no-block', 'toshy-wlroots-dbus.service']], calls
    assert restarts == 0, restarts
    gate_lines = [line for line in proc.stdout.splitlines() if GATE_UNIT in line]
    assert len(gate_lines) == 1 and 'still waits' in gate_lines[0], proc.stdout
    gate_look = calls.index(['is-active', GATE_UNIT])
    assert gate_look > calls.index(['reset-failed', 'toshy-wlroots-dbus.service']), calls


def test_kickstart_without_a_gate_unit():
    """No gate unit (an install from before it: 'is-active' says 'inactive'), the session
    monitor not running: the services are restarted as before."""
    companions = {unit: ('loaded', 'active', 'success', 'enabled') for unit in COMPANIONS}
    with GateWorld([step(0, KDE_ENV)]) as world:
        _kickstart_world(world, companions, gate_active='inactive', sessmon='inactive')
        proc, calls, restarts = _run_kickstart(world)
    assert restarts == 1, (restarts, proc.stdout)
    assert _changing(calls) == [], calls
    assert 'is not running; restarting the Toshy services' in proc.stdout, proc.stdout


def _keymapper_standin(env):
    """A process of this user's with the environment 'env', as the config's main process."""
    return subprocess.Popen([sys.executable, '-I', '-S', '-c', 'import time; time.sleep(90)'],
                            env=env, stdin=subprocess.DEVNULL)


def test_kickstart_restarts_a_config_that_started_incomplete():
    """The keymapper's environment lacks XDG_CURRENT_DESKTOP, which the manager has now: the
    inactive and enabled companions are started for another look (not a disabled or an active
    one), the config is restarted once, and a second run in the same login leaves it."""
    companions = {
        'toshy-kwin-dbus.service': ('loaded', 'inactive', 'success', 'enabled'),
        'toshy-cosmic-dbus.service': ('loaded', 'inactive', 'success', 'disabled'),
        'toshy-polo-dbus.service': ('loaded', 'active', 'success', 'enabled'),
        'toshy-wlroots-dbus.service': ('loaded', 'inactive', 'success', 'enabled'),
    }
    keymapper = _keymapper_standin({'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-0',
                                    'PATH': '/usr/bin'})
    try:
        with GateWorld([step(0, KDE_ENV + ['XDG_SESSION_DESKTOP=KDE'])]) as world:
            _kickstart_world(world, companions, config=[
                f'ActiveState=active\nMainPID={keymapper.pid}\n', 0])
            proc, calls, restarts = _run_kickstart(world)
            marker = world.path('runtime', 'toshy-kickstart-env-restart.c7')
            marker_made = os.path.exists(marker)
            second_proc, second_calls, _ = _run_kickstart(world)
    finally:
        keymapper.kill()
        keymapper.wait(timeout=10)
    changing = _changing(calls)
    assert changing == [['start', '--no-block', 'toshy-kwin-dbus.service'],
                        ['start', '--no-block', 'toshy-wlroots-dbus.service'],
                        ['restart', '--no-block', 'toshy-config.service']], changing
    assert 'it lacks DISPLAY XDG_CURRENT_DESKTOP XDG_SESSION_DESKTOP' in proc.stdout, proc.stdout
    assert marker_made and restarts == 0
    assert len(_changing(second_calls)) == len(changing), second_calls
    assert 'had its restart for that already' in second_proc.stdout, second_proc.stdout


def test_kickstart_leaves_a_complete_config():
    """The keymapper's environment has every session variable the manager has (one value
    differs): nothing is restarted."""
    companions = {unit: ('loaded', 'inactive', 'success', 'enabled') for unit in COMPANIONS}
    keymapper = _keymapper_standin({'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-1',
                                    'XDG_CURRENT_DESKTOP': 'KDE', 'DISPLAY': ':0'})
    try:
        with GateWorld([step(0, KDE_ENV)]) as world:
            _kickstart_world(world, companions, config=[
                f'ActiveState=active\nMainPID={keymapper.pid}\n', 0])
            proc, calls, restarts = _run_kickstart(world)
    finally:
        keymapper.kill()
        keymapper.wait(timeout=10)
    assert _changing(calls) == [] and restarts == 0, (calls, proc.stdout)


# The start, restart and status commands.

def _command_world(world, check_script='waiter'):
    _add_tools(world)
    scripts_dir = world.path('home', '.config', 'toshy', 'scripts')
    os.makedirs(scripts_dir)
    if check_script == 'waiter':
        shutil.copy(WAITER_PATH, os.path.join(scripts_dir, 'tshysvc-session-env'))
    elif check_script == 'broken':
        with open(os.path.join(scripts_dir, 'tshysvc-session-env'), 'w') as broken_file:
            broken_file.write('#!/bin/sh\nexit 5\n')
    if check_script is not None:
        os.chmod(os.path.join(scripts_dir, 'tshysvc-session-env'), 0o755)
    world.set_answers({'list-unit-files': ['', 0], f'is-active {GATE_UNIT}': ['activating\n', 3],
                       f'cat {GATE_UNIT}': ['[Unit]\n', 0]})


def _run_command(world, script_name):
    proc = subprocess.run(['bash', os.path.join(BIN_DIR, script_name)],
                          env=world.env(clock=False), capture_output=True, text=True,
                          timeout=120, stdin=subprocess.DEVNULL)
    return proc, world.calls()


GATED_STARTS = ('toshy-cosmic-dbus.service', 'toshy-polo-dbus.service', 'toshy-kwin-dbus.service',
                'toshy-wlroots-dbus.service', 'toshy-config.service')


def _starts(calls):
    return [call for call in calls if call[:1] == ['start']]


def test_start_commands_never_wait_behind_the_gate():
    for script_name in ('toshy-services-start.sh', 'toshy-services-restart.sh'):
        for label, steps, check_script, blocked in [
                ('waiting (ssh login)', [step(0, ['XDG_SESSION_TYPE=tty'])], 'waiter', True),
                ('ready', [step(0, KDE_ENV, sockets=['run:wayland-0'])], 'waiter', False),
                ('no gate script', [step(0, ['XDG_SESSION_TYPE=tty'])], None, False),
                ('the look fails', [step(0, KDE_ENV, sockets=['run:wayland-0'])], 'broken', True),
                ]:
            with GateWorld(steps) as world:
                _command_world(world, check_script)
                proc, calls = _run_command(world, script_name)
            starts = _starts(calls)
            expected = [['start'] + (['--no-block'] if blocked else []) + [unit]
                        for unit in GATED_STARTS] + [['start', 'toshy-session-monitor.service']]
            assert starts == expected, (script_name, label, starts)
            if label.startswith('waiting'):
                assert 'start by themselves when it arrives' in proc.stdout, proc.stdout
                assert "waiting for: XDG_SESSION_TYPE 'wayland' or 'x11' (now 'tty')" \
                    in proc.stdout, proc.stdout
            elif label == 'the look fails':
                assert 'Could not ask whether the desktop session is ready (status 5)' \
                    in proc.stdout, proc.stdout
            else:
                assert 'start by themselves' not in proc.stdout, (label, proc.stdout)
            reset = ['reset-failed', 'toshy-cosmic-dbus.service', 'toshy-polo-dbus.service',
                     'toshy-kwin-dbus.service', 'toshy-wlroots-dbus.service']
            assert calls.index(reset) < calls.index(starts[0]), (script_name, calls)
            if script_name == 'toshy-services-restart.sh':
                gate_stop = calls.index(['stop', GATE_UNIT])
                assert gate_stop < calls.index(starts[0]), calls


def test_status_names_the_wait():
    with GateWorld([step(0, ['XDG_SESSION_TYPE=wayland', 'XDG_CURRENT_DESKTOP=GNOME'])]) as world:
        _command_world(world)
        proc, calls = _run_command(world, 'toshy-services-status.sh')
    waiting = [line for line in proc.stdout.splitlines() if line.startswith('WAITING:')]
    assert len(waiting) == 1 and 'waiting for: WAYLAND_DISPLAY' in waiting[0], proc.stdout
    assert ['status', GATE_UNIT] in calls, calls
    with GateWorld([step(0, KDE_ENV)]) as world:
        _command_world(world, check_script=None)
        world.set_answers({'list-unit-files': ['', 0], f'is-active {GATE_UNIT}': ['inactive\n', 3]})
        proc, calls = _run_command(world, 'toshy-services-status.sh')
    assert 'WAITING' not in proc.stdout and ['status', GATE_UNIT] not in calls, proc.stdout

# End of file #
