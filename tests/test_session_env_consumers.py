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
    only the loaded window context services that are failed (a mix of failed, active,
    activating, inactive and not-found ones), names each; it does nothing more while the gate
    was activating at its first look and something will start the config, and removes a
    gamescope refusal marker then; otherwise it recovers as before; it restarts the config
    once per login when the keymapper's own environment is not complete by the gate's rule
    and the manager's is, and leaves variables the rule does not need alone; its marker
    counts only as a regular file;
  - the start, restart and status commands: one look with the waiter's '--check'; while the
    gate would wait, one line naming what is missing and starts with '--no-block'; when the
    session is ready, or the install has no gate script, the starts as before.
"""
__version__ = '20261224'

import os
import sys
import shutil
import socket
import subprocess

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir     # noqa: E402

from tests.session_env_standins import GateWorld, step, WAITER_PATH

CONFIG_SCRIPT = os.path.join(SHIPPED_DIR, 'scripts', 'tshysvc-config')
KICKSTART_SCRIPT = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-login-kickstart.sh')
BIN_DIR = os.path.join(SHIPPED_DIR, 'scripts', 'bin')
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
    """The first-start pause is skipped only for a gate that ended with status 0 and an own
    environment complete by the gate's rule ('tshysvc-session-env --judge-self'); kept for a
    soft-ready gate, a missing or unreadable gate, an own environment that is not complete
    (no desktop, the socket missing, type 'tty') and a missing gate script."""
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
        ('stopped while waiting (status 4) by a stray SIGTERM',
            _gate_props('loaded', 'active', 4, 'success'), full_env, False, "status '4'"),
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
        ("own type 'tty' (soft by the gate's rule)", _gate_props('loaded', 'active', 0, 'success'),
            dict(full_env, XDG_SESSION_TYPE='tty'), False, 'not complete, a display in evidence'),
        ('no gate script to judge with', _gate_props('loaded', 'active', 0, 'success'), full_env,
            False, 'no gate script'),
    ]
    for label, props, session_env, skipped, expected_text in cases:
        with GateWorld([step(0, [])]) as world:
            _add_tools(world)
            if not label.startswith('no gate script'):
                _install_waiter(world)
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

def _install_waiter(world):
    """The gate's script where the kickstart, the commands and the config look for it."""
    scripts_dir = os.path.join(make_program_dir(world.path('home', '.config', 'toshy')), 'scripts')
    shutil.copy(WAITER_PATH, os.path.join(scripts_dir, 'tshysvc-session-env'))
    os.chmod(os.path.join(scripts_dir, 'tshysvc-session-env'), 0o755)


# The 'list-jobs' call of the end messages and the kickstart, the config service as its pattern.
CONFIG_LIST_JOBS = 'list-jobs --full --no-legend --no-pager toshy-config.service'


def _config_start_job_list(job_id):
    """The 'list-jobs' lines with a start job of the config service under 'job_id' (none for
    '' or '0'), after a job of another unit."""
    if job_id in ('', '0'):
        return '  77 toshy-kwin-dbus.service start waiting\n'
    return f'  77 toshy-kwin-dbus.service start waiting\n{job_id} toshy-config.service start waiting\n'


def _kickstart_world(world, companions, gate_active='active', sessmon='active', config=None,
                     config_job='', config_active='inactive', extra=None):
    """Answers for the kickstart: 'companions' maps unit -> (LoadState, ActiveState, Result,
    UnitFileState)."""
    _add_tools(world)
    _install_waiter(world)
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
        'show -p Job toshy-config.service': [f'Job={config_job}\n', 0],
        CONFIG_LIST_JOBS: [_config_start_job_list(config_job), 0],
        'is-active toshy-config.service': [f'{config_active}\n',
                                           0 if config_active == 'active' else 3],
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
    """Only a loaded unit in the failed state is reset and started: not an active, activating
    or inactive one, and not a failed one whose unit file is gone ('not-found')."""
    companions = dict(MIXED_COMPANIONS)
    companions['toshy-polo-dbus.service'] = ('not-found', 'failed', 'exit-code', 'enabled')
    with GateWorld([step(0, KDE_ENV, sockets=['run:wayland-0'])]) as world:
        _kickstart_world(world, companions)
        proc, calls, restarts = _run_kickstart(world)
    changing = _changing(calls)
    assert changing == [['reset-failed', 'toshy-kwin-dbus.service'],
                        ['start', '--no-block', 'toshy-kwin-dbus.service'],
                        ['reset-failed', 'toshy-wlroots-dbus.service'],
                        ['start', '--no-block', 'toshy-wlroots-dbus.service']], changing
    assert "'toshy-kwin-dbus.service' is failed (result 'exit-code'); resetting it and " \
        "starting it." in proc.stdout, proc.stdout
    assert "'toshy-wlroots-dbus.service' is failed (result 'start-limit-hit'); resetting it " \
        "and starting it." in proc.stdout, proc.stdout
    assert 'cosmic' not in proc.stdout and 'polo' not in proc.stdout, proc.stdout
    assert restarts == 0, restarts


def _gate_lines(proc):
    return [line for line in proc.stdout.splitlines() if 'still waits' in line]


def test_kickstart_leaves_a_start_queued_behind_the_gate():
    """The gate activating when the kickstart first looks, and the config service's own start
    under way (a start job of the config queued, or the config activating or active): the
    failed companion is still reset (its start queues behind the gate), one line names the
    gate, a session monitor that is not running is started without blocking, nothing else is
    done, and a gamescope refusal marker is removed with its own line."""
    companions = dict(MIXED_COMPANIONS)
    companions['toshy-kwin-dbus.service'] = ('loaded', 'inactive', 'success', 'enabled')
    for label, sessmon, job, config_active, marker in [
            ('config start queued, monitor active', 'active', '1234', 'inactive', False),
            ('config activating, monitor activating', 'activating', '', 'activating', True),
            ('monitor inactive, config start queued', 'inactive', '1897', 'inactive', False),
            ('config active, monitor inactive', 'inactive', '', 'active', False)]:
        with GateWorld([step(0, ['XDG_SESSION_TYPE=tty'])]) as world:
            _kickstart_world(world, companions, gate_active='activating', sessmon=sessmon,
                             config_job=job, config_active=config_active)
            marker_path = world.path('runtime', 'toshy-gamescope-refusal')
            if marker:
                with open(marker_path, 'w', encoding='utf-8') as marker_file:
                    marker_file.write('1766000000\n')
            proc, calls, restarts = _run_kickstart(world)
            marker_left = os.path.exists(marker_path)
        monitor_start = ([['start', '--no-block', 'toshy-session-monitor.service']]
                         if sessmon == 'inactive' else [])
        assert _changing(calls) == [['reset-failed', 'toshy-wlroots-dbus.service'],
                                    ['start', '--no-block', 'toshy-wlroots-dbus.service']] \
            + monitor_start, (label, calls)
        assert restarts == 0, (label, restarts)
        assert len(_gate_lines(proc)) == 1, (label, proc.stdout)
        gate_look = calls.index(['is-active', GATE_UNIT])
        assert gate_look < calls.index(['reset-failed', 'toshy-wlroots-dbus.service']), calls
        assert not marker_left, label
        assert ("is queued behind the session environment gate" in proc.stdout) is marker, \
            (label, proc.stdout)


def test_kickstart_does_not_count_the_monitor_as_a_config_start():
    """The gate activating and the session monitor active or activating, but the config
    service has no job and is not running (a gate pulled in by a companion alone): no early
    exit and no gate line; the kickstart goes on to its other jobs."""
    companions = {unit: ('loaded', 'active', 'success', 'enabled') for unit in COMPANIONS}
    for sessmon in ('active', 'activating'):
        with GateWorld([step(0, ['XDG_SESSION_TYPE=tty'])]) as world:
            _kickstart_world(world, companions, gate_active='activating', sessmon=sessmon)
            proc, calls, restarts = _run_kickstart(world)
        assert _gate_lines(proc) == [], (sessmon, proc.stdout)
        assert CONFIG_LIST_JOBS.split() in calls, (sessmon, calls)
        expected_restarts = 0 if sessmon == 'active' else 1
        assert restarts == expected_restarts, (sessmon, restarts, proc.stdout)


def test_kickstart_says_a_start_after_its_restart_is_queued():
    """The session monitor not running: the kickstart restarts the services; when the config
    service is then inactive with a start job queued (behind a gate that started waiting after
    the kickstart's first look), its line says the start is queued, not that the config is
    'inactive', and a refusal marker is handed on as a queued start."""
    companions = {unit: ('loaded', 'active', 'success', 'enabled') for unit in COMPANIONS}
    for job, marker in (('1897', True), ('1898', False), ('', False)):
        with GateWorld([step(0, KDE_ENV)]) as world:
            _kickstart_world(world, companions, gate_active='inactive', sessmon='inactive',
                             config_job=job)
            marker_path = world.path('runtime', 'toshy-gamescope-refusal')
            if marker:
                with open(marker_path, 'w', encoding='utf-8') as marker_file:
                    marker_file.write('1766000000\n')
            proc, calls, restarts = _run_kickstart(world)
            marker_left = os.path.exists(marker_path)
        assert restarts == 1, (job, proc.stdout)
        queued = "the config service's start is queued behind the session environment gate"
        assert (queued in proc.stdout) is bool(job), (job, proc.stdout)
        assert ("is 'inactive' after the start" in proc.stdout) is (not job), (job, proc.stdout)
        if marker:
            assert not marker_left and 'is queued behind the session environment gate' \
                in proc.stdout, proc.stdout


def test_kickstart_recovers_when_nothing_will_start_the_config():
    """The gate activating, but the session monitor inactive and the config service neither
    queued nor running (a gate pulled in by a companion alone): no early exit; the services are
    restarted as before."""
    companions = {unit: ('loaded', 'active', 'success', 'enabled') for unit in COMPANIONS}
    with GateWorld([step(0, ['XDG_SESSION_TYPE=tty'])]) as world:
        _kickstart_world(world, companions, gate_active='activating', sessmon='inactive')
        proc, calls, restarts = _run_kickstart(world)
    assert restarts == 1 and _gate_lines(proc) == [], (restarts, proc.stdout)
    assert 'is not running; restarting the Toshy services' in proc.stdout, proc.stdout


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


RESTART_COMPANIONS = {
    'toshy-kwin-dbus.service': ('loaded', 'inactive', 'success', 'enabled'),
    'toshy-cosmic-dbus.service': ('loaded', 'inactive', 'success', 'disabled'),
    'toshy-polo-dbus.service': ('loaded', 'active', 'success', 'enabled'),
    'toshy-wlroots-dbus.service': ('loaded', 'inactive', 'success', 'enabled'),
}
MANAGER_FULL = KDE_ENV + ['XDG_SESSION_DESKTOP=KDE', 'DESKTOP_SESSION=plasma']


def _kickstart_with_keymapper(keymapper_env, manager_env=None, before_run=None, runs=1):
    keymapper = _keymapper_standin(dict(keymapper_env, PATH='/usr/bin'))
    results = []
    try:
        with GateWorld([step(0, manager_env or MANAGER_FULL,
                             sockets=['run:wayland-0'])]) as world:
            _kickstart_world(world, RESTART_COMPANIONS, config=[
                f'ActiveState=active\nMainPID={keymapper.pid}\n', 0])
            if before_run:
                before_run(world)
            for _ in range(runs):
                results.append(_run_kickstart(world))
            marker_made = os.path.isfile(world.path('runtime', 'toshy-kickstart-env-restart.c7'))
    finally:
        keymapper.kill()
        keymapper.wait(timeout=10)
    return results, marker_made


RESTART_CALLS = [['start', '--no-block', 'toshy-kwin-dbus.service'],
                 ['start', '--no-block', 'toshy-wlroots-dbus.service'],
                 ['restart', '--no-block', 'toshy-config.service']]


def test_kickstart_restarts_a_config_that_started_incomplete():
    """The keymapper's environment is not complete by the gate's rule while the manager's is:
    the inactive and enabled companions are started for another look (not a disabled or an
    active one), the config is restarted once with a canary line, and a second run in the
    same login leaves it. Cases: no desktop name; type 'tty' while the manager has 'wayland'."""
    for label, keymapper_env in [
            ('no desktop name', {'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-0'}),
            ("type 'tty'", {'XDG_SESSION_TYPE': 'tty', 'WAYLAND_DISPLAY': 'wayland-0',
                            'XDG_CURRENT_DESKTOP': 'KDE'})]:
        results, marker_made = _kickstart_with_keymapper(keymapper_env, runs=2)
        (proc, calls, restarts), (second_proc, second_calls, _) = results
        changing = _changing(calls)
        assert changing == RESTART_CALLS, (label, changing)
        assert 'Toshy start canary: the login kickstart found the keymapper' in proc.stdout, \
            (label, proc.stdout)
        assert marker_made and restarts == 0, label
        assert len(_changing(second_calls)) == len(changing), (label, second_calls)
        assert 'had its restart for that already' in second_proc.stdout, second_proc.stdout


def test_kickstart_leaves_a_config_complete_by_the_rule():
    """A keymapper environment complete by the gate's rule is left alone, even when it lacks
    variables the rule does not need that the manager has now (DESKTOP_SESSION,
    XDG_SESSION_DESKTOP, a late Xwayland DISPLAY) or has a different desktop name; and nothing
    is restarted while the manager's own environment is not complete."""
    complete = {'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-0',
                'XDG_CURRENT_DESKTOP': 'KDE'}
    for label, keymapper_env, manager_env in [
            ('late DESKTOP_SESSION, XDG_SESSION_DESKTOP and DISPLAY', complete, None),
            ('another desktop name', dict(complete, XDG_CURRENT_DESKTOP='plasma'), None),
            ('manager not complete', {'XDG_SESSION_TYPE': 'tty'},
                ['XDG_SESSION_TYPE=wayland', 'XDG_CURRENT_DESKTOP=KDE'])]:
        results, marker_made = _kickstart_with_keymapper(keymapper_env, manager_env)
        proc, calls, restarts = results[0]
        assert _changing(calls) == [] and restarts == 0, (label, calls, proc.stdout)
        assert not marker_made and 'canary' not in proc.stdout, (label, proc.stdout)


def test_kickstart_marker_must_be_a_regular_file():
    """Something other than a regular file at the marker's path (a folder, a link to a file, a
    named pipe) is no marker and no place to make one: no restart, one line, no hang."""
    keymapper_env = {'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-0'}

    def folder(world):
        os.mkdir(world.path('runtime', 'toshy-kickstart-env-restart.c7'))

    def link(world):
        with open(world.path('home', 'elsewhere'), 'w', encoding='utf-8'):
            pass
        os.symlink(world.path('home', 'elsewhere'),
                   world.path('runtime', 'toshy-kickstart-env-restart.c7'))

    def pipe(world):
        os.mkfifo(world.path('runtime', 'toshy-kickstart-env-restart.c7'))

    for maker in (folder, link, pipe):
        results, _ = _kickstart_with_keymapper(keymapper_env, before_run=maker)
        proc, calls, restarts = results[0]
        assert _changing(calls) == [] and restarts == 0, (maker.__name__, calls)
        assert 'is not a regular file of this user' in proc.stdout, (maker.__name__, proc.stdout)


# The start, restart and status commands.

def _command_world(world, check_script='waiter'):
    _add_tools(world)
    scripts_dir = os.path.join(make_program_dir(world.path('home', '.config', 'toshy')), 'scripts')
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


COMMAND_SHAPES = [
    # label, timeline, gate script, starts with --no-block, a text in the output
    ('waiting (ssh login)', [step(0, ['XDG_SESSION_TYPE=tty'])], 'waiter', True,
        "start by themselves when it arrives ('toshy-session-env.service' is waiting for: "
        "XDG_SESSION_TYPE 'wayland' or 'x11' (now 'tty')"),
    ('soft (sway from a console)', [step(0, ['XDG_SESSION_TYPE=tty', 'WAYLAND_DISPLAY=wayland-1',
                                             'XDG_CURRENT_DESKTOP=sway'],
                                         sockets=['run:wayland-1'])], 'waiter', True,
        'or at the latest once the desktop session\'s values have stayed unchanged for 3 s'),
    ('weak (a DISPLAY without its X socket)',
        [step(0, ['XDG_SESSION_TYPE=unspecified', 'DISPLAY=:4', 'XDG_CURRENT_DESKTOP=XFCE'])],
        'waiter', True, 'have stayed unchanged for 30 s'),
    ('ready', [step(0, KDE_ENV, sockets=['run:wayland-0'])], 'waiter', False, None),
    ('no gate script', [step(0, ['XDG_SESSION_TYPE=tty'])], None, False, None),
    ('the look fails', [step(0, KDE_ENV, sockets=['run:wayland-0'])], 'broken', True,
        'Could not ask whether the desktop session is ready (status 5)'),
]


def test_start_commands_block_only_when_fully_ready():
    """toshy-services-start and -restart: one look with the gate's script; the gated units
    start with '--no-block' unless the session is fully ready (waiting, soft, weak, or a look
    that fails), the script's one line says what the gate waits for or settles on, and the
    session monitor's start is never '--no-block'. Failed companions are cleared first, and the
    restart stops the gate before it starts the units."""
    for script_name in ('toshy-services-start.sh', 'toshy-services-restart.sh'):
        for label, steps, check_script, blocked, expected_text in COMMAND_SHAPES:
            with GateWorld(steps) as world:
                _command_world(world, check_script)
                proc, calls = _run_command(world, script_name)
            starts = _starts(calls)
            expected = [['start'] + (['--no-block'] if blocked else []) + [unit]
                        for unit in GATED_STARTS] + [['start', 'toshy-session-monitor.service']]
            assert starts == expected, (script_name, label, starts)
            if expected_text is None:
                assert 'start by themselves' not in proc.stdout, (label, proc.stdout)
                assert 'Could not ask' not in proc.stdout, (label, proc.stdout)
            else:
                matching = [line for line in proc.stdout.splitlines() if expected_text in line]
                assert len(matching) == 1, (script_name, label, proc.stdout)
            reset = ['reset-failed', 'toshy-cosmic-dbus.service', 'toshy-polo-dbus.service',
                     'toshy-kwin-dbus.service', 'toshy-wlroots-dbus.service']
            assert calls.index(reset) < calls.index(starts[0]), (script_name, calls)
            if script_name == 'toshy-services-restart.sh':
                gate_stop = calls.index(['stop', GATE_UNIT])
                assert gate_stop < calls.index(starts[0]), calls


GAMESCOPE_LINE = "this looks like a gamescope session ('Game Mode')"


def test_start_commands_say_queued_and_not_gamescope():
    """toshy-services-start and -restart with the gate waiting: the config service is inactive
    with a start job queued and a refusal marker is left from an earlier session. The
    gamescope line is printed only when the config service has no job; the closing line says
    the start is queued behind the gate, or that the services started (restarted)."""
    closing = {'toshy-services-start.sh': 'Toshy systemd services started.',
               'toshy-services-restart.sh': 'Toshy systemd services restarted.'}
    for script_name in ('toshy-services-start.sh', 'toshy-services-restart.sh'):
        for label, job, config_state, marker, gamescope_said in [
                ('queued, stale marker', '1897', 'inactive', True, False),
                ('queued, no marker', '1901', 'inactive', False, False),
                ('refused (no job, marker)', '', 'inactive', True, True),
                ('started', '', 'active', True, False),
                ('job 0 counts as none', '0', 'inactive', True, True)]:
            with GateWorld([step(0, ['XDG_SESSION_TYPE=tty'])]) as world:
                _command_world(world)
                answers = {'list-unit-files': ['', 0],
                           f'is-active {GATE_UNIT}': ['activating\n', 3],
                           CONFIG_LIST_JOBS: [_config_start_job_list(job), 0],
                           'is-active toshy-config.service': [
                               f'{config_state}\n', 0 if config_state == 'active' else 3]}
                world.set_answers(answers)
                if marker:
                    with open(world.path('runtime', 'toshy-gamescope-refusal'), 'w',
                              encoding='utf-8') as marker_file:
                        marker_file.write('1766000000\n')
                proc, calls = _run_command(world, script_name)
            queued_said = 'Toshy systemd services queued: their start waits behind' in proc.stdout
            has_job = job not in ('', '0')
            assert (GAMESCOPE_LINE in proc.stdout) is gamescope_said, \
                (script_name, label, proc.stdout)
            assert queued_said is has_job, (script_name, label, proc.stdout)
            assert (closing[script_name] in proc.stdout) is (not has_job), \
                (script_name, label, proc.stdout)


def test_restart_stops_every_waiting_unit_before_the_gate():
    """toshy-services-restart: the session monitor, the config service and the four window
    context D-Bus services are stopped before the gate, so a stop of a waiting gate never
    releases a queued start that the restart's own stop would then kill; the monitor first."""
    stopped_first = ('toshy-session-monitor.service', 'toshy-config.service',
                     'toshy-cosmic-dbus.service', 'toshy-polo-dbus.service',
                     'toshy-kwin-dbus.service', 'toshy-wlroots-dbus.service')
    with GateWorld([step(0, ['XDG_SESSION_TYPE=tty'])]) as world:
        _command_world(world)
        proc, calls = _run_command(world, 'toshy-services-restart.sh')
    stops = [call[1] for call in calls if call[:1] == ['stop']]
    assert stops == list(stopped_first) + [GATE_UNIT], stops
    gate_stop = calls.index(['stop', GATE_UNIT])
    assert gate_stop < calls.index(_starts(calls)[0]), calls


def _setup_world(world, check_script):
    """The install folder the setup scripts copy from (the checkout's units and import entry),
    and a stand-in for the remove command they run first."""
    _command_world(world, check_script)
    program = make_program_dir(world.path('home', '.config', 'toshy'))
    shutil.copytree(os.path.join(SHIPPED_DIR, 'systemd-user-service-units'),
                    os.path.join(program, 'systemd-user-service-units'))
    shutil.copytree(os.path.join(SHIPPED_DIR, 'desktop-files'), os.path.join(program, 'desktop-files'))
    remove_path = world.path('home', '.local', 'bin', 'toshy-systemd-remove')
    os.makedirs(os.path.dirname(remove_path), exist_ok=True)
    with open(remove_path, 'w', encoding='utf-8') as remove_file:
        remove_file.write('#!/bin/sh\nexit 0\n')
    os.chmod(remove_path, 0o755)


def test_setup_scripts_block_only_when_fully_ready():
    """The systemd setup scripts, run whole against stand-ins in the world's home: the units
    start with '--no-block' unless the session is fully ready, never the session monitor."""
    setup_units = ('toshy-cosmic-dbus.service', 'toshy-polo-dbus.service',
                   'toshy-kwin-dbus.service', 'toshy-wlroots-dbus.service', 'toshy-config.service')
    for script_name in ('toshy-systemd-setup.sh', 'toshy-systemd-setup-debug.sh'):
        for label, steps, check_script, blocked, expected_text in COMMAND_SHAPES:
            with GateWorld(steps) as world:
                _setup_world(world, check_script)
                env = world.env(clock=False)
                env['USER'] = 'toshy-test-user'
                proc = subprocess.run(['bash', os.path.join(BIN_DIR, script_name)], env=env,
                                      capture_output=True, text=True, timeout=120,
                                      stdin=subprocess.DEVNULL)
                starts = _starts(world.calls())
                unit_copied = os.path.isfile(world.path('home', '.config', 'systemd', 'user',
                                                        GATE_UNIT))
            expected = [['start'] + (['--no-block'] if blocked else []) + [unit]
                        for unit in setup_units] + [['start', 'toshy-session-monitor.service']]
            assert starts == expected, (script_name, label, starts, proc.stdout[-2000:])
            assert unit_copied, (script_name, label)
            if expected_text is not None:
                assert expected_text in proc.stdout, (script_name, label, proc.stdout)


def test_remove_stops_every_unit_before_the_gate():
    """toshy-systemd-remove: each unit is stopped whether or not 'is-active' says it runs (a
    start queued behind the gate is 'inactive', and only a stop cancels it), and the gate is
    stopped after all of them, so stopping it never releases a queued start."""
    units = ('toshy-cosmic-dbus.service', 'toshy-polo-dbus.service', 'toshy-kwin-dbus.service',
             'toshy-wlroots-dbus.service', 'toshy-config.service',
             'toshy-session-monitor.service', 'toshy-start-notice.service')
    with GateWorld([step(0, [])]) as world:
        _command_world(world)
        unit_dir = world.path('home', '.config', 'systemd', 'user')
        os.makedirs(unit_dir)
        for unit in units + (GATE_UNIT,):
            with open(os.path.join(unit_dir, unit), 'w', encoding='utf-8') as unit_file:
                unit_file.write('[Unit]\n')
        env = world.env(clock=False)
        env['USER'] = 'toshy-test-user'
        proc = subprocess.run(['bash', os.path.join(BIN_DIR, 'toshy-systemd-remove.sh')],
                              env=env, capture_output=True, text=True, timeout=120,
                              stdin=subprocess.DEVNULL)
        calls = world.calls()
        left = sorted(os.listdir(unit_dir))
    stops = [call[1] for call in calls if call[:1] == ['stop']]
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert sorted(stops) == sorted(units + (GATE_UNIT,)) and stops[-1] == GATE_UNIT, stops
    assert left == [], left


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
