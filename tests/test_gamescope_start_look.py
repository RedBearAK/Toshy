#!/usr/bin/env python3
"""
tests/test_gamescope_start_look.py

The start commands' look before they start the units ('tshysvc-session-env --before-start')
in a gamescope session ("Game Mode"). The look first asks the units' own session check what
the session is ('tshysvc-session-check --session-kind'). When it says gamescope, the units'
start condition will skip the gate and the units within a second, so the commands print no
line on what the gate waits for and no "queued" line, but the gamescope line and a closing
line that the services do not start in this session. When it says another session, or cannot
tell, the commands go on as they did without the question.

  - The matrix, against the stand-ins of 'tests/session_env_standins.py' (a stand-in session
    check that answers 80, 0 or 1): gamescope yes / no / cannot tell against a gate that is
    ready, settling or waiting, for 'toshy-services-start', 'toshy-services-restart',
    'toshy-systemd-setup' and 'toshy-systemd-setup-debug'.
  - The real session check, its runtime helper and 'toshy_common/gamescope_session.py' behind
    the look, with the stand-in 'loginctl' and 'systemctl' of 'tests/gamescope_standins.py'
    (session facts recorded in a SteamOS guest): Game Mode, Desktop Mode, and no display
    session on a system with gamescope sessions (the check cannot tell).

Everything runs in folders of the tests' own; no real 'systemctl' or 'loginctl' is reached.
"""
__version__ = '20261224'

import os
import sys
import shutil
import subprocess

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import TESTS_DIR, program_dir     # noqa: E402
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

from tests.session_env_standins import GateWorld, step, WAITER_PATH          # noqa: E402
from tests.test_session_env_consumers import (_command_world, _setup_world,  # noqa: E402
                                              _run_command, _starts, KDE_ENV, GATE_UNIT,
                                              BIN_DIR)
from tests.test_gamescope_service_scripts import (_ScriptHome, _game_world,  # noqa: E402
                                                  _desktop_world)
import gamescope_standins as standins                                        # noqa: E402

GAMESCOPE_LINE = ("The config service did not start: this looks like a gamescope session "
                  "('Game Mode').")
NOT_STARTED_LINE = ("Toshy systemd services not started: they do not start in this gamescope "
                    "session ('Game Mode') and start at the next login to a desktop session.")
GATE_LINE_WORDS = 'start by themselves'
QUEUED_WORDS = 'Toshy systemd services queued'

GATED_UNITS = ('toshy-cosmic-dbus.service', 'toshy-polo-dbus.service', 'toshy-kwin-dbus.service',
               'toshy-wlroots-dbus.service', 'toshy-config.service')

# The session check's answers to '--session-kind'.
SESSION_KINDS = [('gamescope', 80), ('desktop', 0), ('cannot tell', 1)]

# The gate's look: label, timeline, '--before-start' status without the session check.
GATE_SHAPES = [
    ('ready', [step(0, KDE_ENV, sockets=['run:wayland-0'])], 0),
    ('settling', [step(0, ['XDG_SESSION_TYPE=tty', 'WAYLAND_DISPLAY=wayland-1',
                           'XDG_CURRENT_DESKTOP=sway'], sockets=['run:wayland-1'])], 3),
    # Game Mode's own values in the user manager (a SteamOS guest): no DISPLAY yet.
    ('waiting', [step(0, ['XDG_SESSION_TYPE=x11', 'XDG_CURRENT_DESKTOP=gamescope',
                          'DESKTOP_SESSION=gamescope-wayland'])], 1),
]

COMMANDS = ('toshy-services-start.sh', 'toshy-services-restart.sh', 'toshy-systemd-setup.sh',
            'toshy-systemd-setup-debug.sh')


def _session_check_standin(world, status):
    """A stand-in 'tshysvc-session-check' in the world's install folder: logs its arguments
    and exits 'status'."""
    check_path = os.path.join(program_dir(world.path('home', '.config', 'toshy')), 'scripts', 'tshysvc-session-check')
    with open(check_path, 'w', encoding='utf-8') as check_file:
        check_file.write('#!/bin/sh\necho "$*" >> "$GATE_WORLD/session-check.log"\n'
                         f'echo "Toshy session check (stand-in): status {status}"\n'
                         f'exit {status}\n')
    os.chmod(check_path, 0o755)


def _session_check_calls(world):
    log_path = world.path('session-check.log')
    if not os.path.exists(log_path):
        return []
    with open(log_path, encoding='utf-8') as log_file:
        return log_file.read().splitlines()


def _run_in_world(world, script_name):
    if script_name.startswith('toshy-systemd-setup'):
        env = world.env(clock=False)
        env['USER'] = 'toshy-test-user'
        proc = subprocess.run(['bash', os.path.join(BIN_DIR, script_name)], env=env,
                              capture_output=True, text=True, timeout=120,
                              stdin=subprocess.DEVNULL)
        return proc, world.calls()
    return _run_command(world, script_name)


def test_gamescope_look_matrix():
    """For each command, session kind and gate shape: what is printed and how the units are
    started. A config start job is queued in every case (as in Game Mode, where the start
    waits for the gate's start condition for a moment), so a "queued" line would show."""
    for script_name in COMMANDS:
        setup = script_name.startswith('toshy-systemd-setup')
        for kind, kind_status in SESSION_KINDS:
            for shape, steps, gate_status in GATE_SHAPES:
                label = (script_name, kind, shape)
                with GateWorld(steps) as world:
                    if setup:
                        _setup_world(world, 'waiter')
                    else:
                        _command_world(world)
                    world.set_answers({'list-unit-files': ['', 0],
                                       f'is-active {GATE_UNIT}': ['activating\n', 3],
                                       f'cat {GATE_UNIT}': ['[Unit]\n', 0],
                                       'list-jobs --full --no-legend --no-pager '
                                       'toshy-config.service': [
                                           '2113 toshy-config.service start waiting\n', 0],
                                       'is-active toshy-config.service': ['inactive\n', 3]})
                    _session_check_standin(world, kind_status)
                    proc, calls = _run_in_world(world, script_name)
                    check_calls = _session_check_calls(world)
                out = proc.stdout
                assert check_calls == ['--session-kind'], (label, check_calls)
                assert 'Could not ask' not in out, (label, out)
                starts = _starts(calls)
                no_block = kind == 'gamescope' or gate_status != 0
                expected = [['start'] + (['--no-block'] if no_block else []) + [unit]
                            for unit in GATED_UNITS] + [['start', 'toshy-session-monitor.service']]
                assert starts == expected, (label, starts)
                if kind == 'gamescope':
                    assert GATE_LINE_WORDS not in out, (label, out)
                    assert QUEUED_WORDS not in out, (label, out)
                    assert out.count(GAMESCOPE_LINE) == 1, (label, out)
                    assert out.count(NOT_STARTED_LINE) == 1, (label, out)
                    assert 'Toshy systemd services started.' not in out, (label, out)
                    assert 'Toshy systemd services restarted.' not in out, (label, out)
                    continue
                assert GAMESCOPE_LINE not in out and NOT_STARTED_LINE not in out, (label, out)
                gate_lines = [line for line in out.splitlines() if GATE_LINE_WORDS in line]
                assert len(gate_lines) == (0 if gate_status == 0 else 1), (label, out)
                if not setup:
                    assert (QUEUED_WORDS in out) is True, (label, out)
    return True


def test_gamescope_look_needs_the_gamescope_answer():
    """Only the gamescope answer changes the look: a session check that is missing, or that
    answers with the status of its time limit or a crash, leaves the gate's line as it was."""
    for status in (124, 137, 2):
        with GateWorld(GATE_SHAPES[2][1]) as world:
            _command_world(world)
            _session_check_standin(world, status)
            proc, _ = _run_command(world, 'toshy-services-start.sh')
        assert GAMESCOPE_LINE not in proc.stdout, (status, proc.stdout)
        assert GATE_LINE_WORDS in proc.stdout, (status, proc.stdout)
    with GateWorld(GATE_SHAPES[2][1]) as world:
        _command_world(world)
        status, lines, _ = world.run_waiter(args=('--before-start',), timeout=30)
    assert status == 1 and len(lines) == 1 and GATE_LINE_WORDS in lines[0], (status, lines)
    return True


# The real session check behind the look.

def _real_check_home(world):
    home = _ScriptHome(world, config={'state': 'inactive', 'status': '0'},
                       session_files=standins.STEAMOS_SESSION_FILES)
    shutil.copy(WAITER_PATH, os.path.join(program_dir(home.config_dir), 'scripts', 'tshysvc-session-env'))
    os.chmod(os.path.join(program_dir(home.config_dir), 'scripts', 'tshysvc-session-env'), 0o755)
    os.makedirs(os.path.join(home.root, 'x11'), exist_ok=True)
    return home


def test_gamescope_look_with_the_real_check():
    """'toshy-services-start' and '-restart' with the real session check: in Game Mode the
    gamescope lines and no gate line, and the check left no marker of its own (the units'
    start condition leaves it); in Desktop Mode and with no display session (cannot tell) the
    gate's line as before and no gamescope lines."""
    look_env = {'TOSHY_SESSION_ENV_TEST_ONLY': 'yes-in-a-test'}
    for helper_name in ('toshy-services-start.sh', 'toshy-services-restart.sh'):
        for label, world, gamescope in (
                ('Game Mode', _game_world(refuse=True), True),
                ('Desktop Mode', _desktop_world(), False),
                ('no display session', standins.guest_world('', '', [], standins.GAME_ENV),
                 False)):
            home = _real_check_home(world)
            try:
                env = dict(look_env, TOSHY_SESSION_ENV_X11_DIR=os.path.join(home.root, 'x11'))
                status, output, _ = home.run(os.path.join(BIN_DIR, helper_name), env)
                python_log = home.read_log('python.log')
                marker = os.path.exists(home.marker_path())
            finally:
                home.close()
            case = (helper_name, label)
            assert status == 0, (case, output)
            assert 'gamescope_session session-kind' in python_log, (case, python_log)
            assert (GAMESCOPE_LINE in output) is gamescope, (case, output)
            assert (NOT_STARTED_LINE in output) is gamescope, (case, output)
            assert (GATE_LINE_WORDS in output) is (not gamescope), (case, output)
            assert not marker, (case, 'the look left a refusal marker')
    return True


def main() -> int:
    tests = [test_gamescope_look_matrix, test_gamescope_look_needs_the_gamescope_answer,
             test_gamescope_look_with_the_real_check]
    failed = 0
    for test in tests:
        try:
            test()
            print(f'PASS {test.__name__}')
        except AssertionError as failure:
            failed += 1
            print(f'FAIL {test.__name__}: {failure}')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())

# End of file #
