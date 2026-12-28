#!/usr/bin/env python3
"""
tests/test_start_look_interrupt.py

Ctrl+C or SIGTERM while a start command takes its look before the starts
('tshysvc-session-env --before-start', under coreutils 'timeout'). 'timeout' puts itself in a
process group of its own, so the terminal's Ctrl+C reaches only the command's own shell; the
command must then end at once with status 130 (143 for SIGTERM), one line saying what was
not done, and no start, stop, reset or enable call. ('toshy-systemd-setup' has enabled the units
before its look, so that an interrupted update does not leave them switched off.)

  - Each command runs in a session and process group of its own, as at a terminal, with a
    stand-in look that records its pid and sleeps 8 s. Once the look runs, the test sends
    SIGINT to that process group (what the terminal's Ctrl+C does), or SIGTERM to the
    command's pid alone, and measures how long the command takes to end.
  - The look itself is gone afterwards (ended by its pid through 'timeout').
  - Uninterrupted, the look's status still decides the starts: 0 starts and waits for them,
    3 starts them with '--no-block'.

Everything runs in folders of the tests' own (the 'GateWorld' of 'tests/session_env_standins.py')
with the stand-in 'systemctl'; signals go only to the test's own children.
"""
__version__ = '20261228'

import os
import sys
import time
import signal
import subprocess

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import TESTS_DIR, program_dir     # noqa: E402
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

from tests.session_env_standins import GateWorld, step                         # noqa: E402
from tests.test_session_env_consumers import (_command_world, _setup_world,  # noqa: E402
                                              _starts, KDE_ENV, BIN_DIR)

INTERRUPTED_LINES = {
    'toshy-services-start.sh': "Interrupted; the Toshy services were not started.",
    'toshy-services-restart.sh': "Interrupted; the Toshy services were not stopped or started.",
    'toshy-systemd-setup.sh': ("Interrupted; the Toshy unit files are in place, but the services "
                               "were not started (run 'toshy-systemd-setup' again)."),
    'toshy-systemd-setup-debug.sh': ("Interrupted; the Toshy unit files are in place, but the "
                                     "services were not enabled or started (run "
                                     "'toshy-systemd-setup-debug' again)."),
}

# Calls that change the state of a unit; none may follow an interrupted look.
STATE_CHANGING = ('start', 'stop', 'restart', 'reset-failed', 'enable', 'reenable', 'disable')

LOOK_SECS = 8


def _look_standin(world, status=0, secs=LOOK_SECS):
    """A stand-in look: records its pid (the 'sleep' it becomes), then sleeps 'secs' seconds
    with the real 'sleep' and exits with the sleep's status, or 'status' when secs is 0."""
    look_path = os.path.join(program_dir(world.path('home', '.config', 'toshy')), 'scripts', 'tshysvc-session-env')
    with open(look_path, 'w', encoding='utf-8') as look_file:
        if secs:
            look_file.write('#!/bin/sh\necho "$$" > "$GATE_WORLD/look.pid.tmp"\n'
                            'mv "$GATE_WORLD/look.pid.tmp" "$GATE_WORLD/look.pid"\n'
                            f'exec /usr/bin/sleep {secs}\n')
        else:
            look_file.write(f'#!/bin/sh\necho "Look (stand-in): status {status}"\nexit {status}\n')
    os.chmod(look_path, 0o755)


def _world_for(world, script_name):
    if script_name.startswith('toshy-systemd-setup'):
        _setup_world(world, None)
    else:
        _command_world(world, None)


def _env_for(world, script_name):
    env = world.env(clock=False)
    if script_name.startswith('toshy-systemd-setup'):
        env['USER'] = 'toshy-test-user'
    return env


def _default_sigint():
    # A run started behind '&' in a non-interactive shell inherits SIGINT ignored, and a
    # shell cannot trap a signal ignored at its start: give the command the terminal's default.
    signal.signal(signal.SIGINT, signal.SIG_DFL)


def _alive(pid):
    try:
        with open(f'/proc/{pid}/stat', encoding='utf-8') as stat_file:
            state = stat_file.read().rpartition(')')[2].split()[0]
    except (FileNotFoundError, ProcessLookupError, IndexError):
        return False
    return state != 'Z'


def _interrupt(script_name, signum, to_group):
    """Run the command until its look runs, send the signal, and return (status, output,
    seconds from the signal to the command's end, state calls, the look still alive)."""
    with GateWorld([step(0, KDE_ENV, sockets=['run:wayland-0'])]) as world:
        _world_for(world, script_name)
        _look_standin(world)
        out_path = world.path('out.txt')
        with open(out_path, 'w', encoding='utf-8') as out_file:
            proc = subprocess.Popen(['bash', os.path.join(BIN_DIR, script_name)],
                                    env=_env_for(world, script_name), stdout=out_file,
                                    stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    start_new_session=True, preexec_fn=_default_sigint)
        try:
            pid_path = world.path('look.pid')
            deadline = time.monotonic() + 60
            while not os.path.exists(pid_path):
                assert proc.poll() is None, (script_name, 'ended before its look',
                                             open(out_path, encoding='utf-8').read())
                assert time.monotonic() < deadline, (script_name, 'the look did not start')
                time.sleep(0.05)
            with open(pid_path, encoding='utf-8') as pid_file:
                look_pid = int(pid_file.read().strip())
            sent = time.monotonic()
            if to_group:
                os.killpg(proc.pid, signum)
            else:
                os.kill(proc.pid, signum)
            status = proc.wait(timeout=30)
            took = time.monotonic() - sent
            look_deadline = time.monotonic() + 3
            while _alive(look_pid) and time.monotonic() < look_deadline:
                time.sleep(0.05)
            look_alive = _alive(look_pid)
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=10)
        with open(out_path, encoding='utf-8') as out_file:
            output = out_file.read()
        state_calls = [call for call in world.calls() if call[:1] and call[0] in STATE_CHANGING]
        return status, output, took, state_calls, look_alive


def test_ctrl_c_during_the_look_ends_the_command_at_once():
    """SIGINT to the command's process group while the look sleeps: status 130, the command's
    own line, no state-changing call after the look began, the look gone, well before the look would have ended."""
    for script_name, line in INTERRUPTED_LINES.items():
        status, output, took, state_calls, look_alive = _interrupt(script_name, signal.SIGINT,
                                                                   to_group=True)
        label = (script_name, output)
        assert status == 130, label
        assert line in output.splitlines(), label
        assert 'Toshy systemd services started' not in output, label
        assert 'restarted' not in output, label
        if script_name == 'toshy-systemd-setup.sh':
            assert [call[0] for call in state_calls] == ['reenable'] * 6, (label, state_calls)
        else:
            assert state_calls == [], (label, state_calls)
        assert not look_alive, label
        assert took < 3, (label, took)


def test_sigterm_during_the_look_ends_the_command_at_once():
    """SIGTERM to the command's pid alone: status 143, the line, no state-changing call, and
    the look ended with it."""
    for script_name in ('toshy-services-start.sh', 'toshy-services-restart.sh'):
        status, output, took, state_calls, look_alive = _interrupt(script_name, signal.SIGTERM,
                                                                   to_group=False)
        label = (script_name, output)
        assert status == 143, label
        assert INTERRUPTED_LINES[script_name] in output.splitlines(), label
        assert state_calls == [], (label, state_calls)
        assert not look_alive, label
        assert took < 3, (label, took)


def test_uninterrupted_look_still_decides_the_starts():
    """Without a signal the look's status goes through as before: 0 starts the units and
    waits for them, 3 starts the gated units with '--no-block'; the session monitor's start
    never has it, and no interrupted line is printed."""
    for script_name in ('toshy-services-start.sh', 'toshy-services-restart.sh'):
        for look_status, no_block in ((0, False), (3, True)):
            with GateWorld([step(0, KDE_ENV, sockets=['run:wayland-0'])]) as world:
                _world_for(world, script_name)
                _look_standin(world, status=look_status, secs=0)
                proc = subprocess.run(['bash', os.path.join(BIN_DIR, script_name)],
                                      env=_env_for(world, script_name), capture_output=True,
                                      text=True, timeout=120, stdin=subprocess.DEVNULL)
                label = (script_name, look_status, proc.stdout, proc.stderr)
                assert proc.returncode == 0, label
                assert f'Look (stand-in): status {look_status}' in proc.stdout, label
                assert 'Interrupted;' not in proc.stdout, label
                starts = _starts(world.calls())
                assert len(starts) == 6, (label, starts)
                for call in starts:
                    if call[-1] == 'toshy-session-monitor.service':
                        assert '--no-block' not in call, (label, call)
                    else:
                        assert ('--no-block' in call) == no_block, (label, call)


# End of file #
