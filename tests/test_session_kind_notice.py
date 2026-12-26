#!/usr/bin/env python3
"""
tests/test_session_kind_notice.py

The start commands' look ('tshysvc-session-env --before-start') first asks the units' session
check what the session is ('tshysvc-session-check --session-kind', at most 6 s). When the check
takes longer than about 1 s, one line says what the look waits for; a quick check adds no line
and no time. Stand-in checks in a world of 'tests/session_env_standins.py': a slow one (about
2.5 s) answering 1 or 80, and a quick one. The real clock counts for this notice (the world's
test clock moves only the gate's own pauses).
"""
__version__ = '20261224'

import os
import sys
import time

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import make_program_dir     # noqa: E402

from tests.session_env_standins import GateWorld, step                       # noqa: E402

NOTICE = ("Asking Toshy's session check ('tshysvc-session-check --session-kind') whether this "
          "is a gamescope session ('Game Mode'); waiting for up to 6 s for its answer.")
READY_STEPS = [step(0, ['XDG_SESSION_TYPE=wayland', 'WAYLAND_DISPLAY=wayland-0',
                        'XDG_CURRENT_DESKTOP=KDE'], sockets=['run:wayland-0'])]
WAITING_STEPS = [step(0, ['XDG_SESSION_TYPE=tty'])]


def _check_standin(world, pause_secs, status):
    program = make_program_dir(world.path('home', '.config', 'toshy'))
    check_path = os.path.join(program, 'scripts', 'tshysvc-session-check')
    with open(check_path, 'w', encoding='utf-8') as check_file:
        check_file.write(f'#!/bin/sh\n/bin/sleep {pause_secs}\nexit {status}\n')
    os.chmod(check_path, 0o755)


def _look(steps, pause_secs, status):
    with GateWorld(steps) as world:
        _check_standin(world, pause_secs, status)
        started = time.monotonic()
        look_status, lines, err = world.run_waiter(args=('--before-start',), timeout=60)
        took = time.monotonic() - started
    return look_status, lines, err, took


def test_slow_check_is_named():
    """A check that takes about 2.5 s: the notice once, before the look's own outcome, for a
    ready session (exit 0, the notice its only line), a waiting one (exit 1, the gate's line
    after it) and a gamescope answer (exit 80, the notice its only line)."""
    for label, steps, status, expected_status, expected_lines in [
            ('ready', READY_STEPS, 1, 0, 1),
            ('waiting', WAITING_STEPS, 0, 1, 2),
            ('gamescope', READY_STEPS, 80, 80, 1)]:
        look_status, lines, err, took = _look(steps, 2.5, status)
        assert look_status == expected_status, (label, look_status, lines, err)
        assert lines.count(NOTICE) == 1 and lines[0] == NOTICE, (label, lines)
        assert len(lines) == expected_lines, (label, lines)
        assert 'Terminated' not in err, (label, err)
        assert took < 6, (label, took)


def test_quick_check_adds_nothing():
    """A quick check: no notice, no extra time, the outcome as before."""
    for label, steps, status, expected_status, expected_lines in [
            ('ready', READY_STEPS, 1, 0, 0),
            ('waiting', WAITING_STEPS, 0, 1, 1),
            ('gamescope', READY_STEPS, 80, 80, 0)]:
        look_status, lines, err, took = _look(steps, 0, status)
        assert look_status == expected_status, (label, look_status, lines, err)
        assert NOTICE not in lines and len(lines) == expected_lines, (label, lines)
        assert err == '', (label, err)
        assert took < 0.9, (label, took)

# End of file #
