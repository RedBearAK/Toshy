#!/usr/bin/env python3
"""
tests/test_session_env_stop.py

A stop of the session environment gate while it waits ('scripts/tshysvc-session-env'): the
waiter runs as a real child process of the test, against the stand-in 'systemctl' of
'tests/session_env_standins.py' and the real clock (so its pauses are real pauses), and gets a
real SIGTERM, sent to its exact pid while it sits in a pause. It must end at once with one line
naming what it waited for and its stopped status, which the gate's unit lists in
SuccessExitStatus= (so systemd records a clean end, not a failure) and which the config
service's first-start pause does not read as a ready.
"""
__version__ = '20261223'

import os
import re
import sys
import time
import signal
import subprocess

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

from tests.session_env_standins import GateWorld, step, WAITER_PATH

UNIT_PATH = os.path.join(SHIPPED_DIR, 'systemd-user-service-units', 'toshy-session-env.service')


def _stopped_status():
    with open(WAITER_PATH, encoding='utf-8') as waiter_file:
        found = re.search(r'^STOPPED_STATUS=(\d+)\b', waiter_file.read(), re.M)
    assert found, 'no STOPPED_STATUS in the waiter'
    return int(found.group(1))


def _in_pause(pid):
    """Whether the process sits in a wait of its own (no child, sleeping in poll or select),
    as the waiter does in its 'read' with a time limit."""
    try:
        with open(f'/proc/{pid}/task/{pid}/children', encoding='utf-8') as children_file:
            children = children_file.read().split()
        with open(f'/proc/{pid}/wchan', encoding='utf-8') as wchan_file:
            wchan = wchan_file.read()
        with open(f'/proc/{pid}/stat', encoding='utf-8') as stat_file:
            state = stat_file.read().rsplit(')', 1)[1].split()[0]
    except OSError:
        return False, ''
    return (not children and state == 'S' and ('poll' in wchan or 'select' in wchan)), wchan


def test_sigterm_in_the_pause_ends_clean():
    stopped_status = _stopped_status()
    # Type 'tty' with a desktop name and no display (an ssh login): the gate waits.
    steps = [step(0, ['XDG_SESSION_TYPE=tty', 'XDG_CURRENT_DESKTOP=KDE'])]
    with GateWorld(steps) as world:
        proc = subprocess.Popen(['bash', WAITER_PATH], env=world.env(clock=False),
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        try:
            first_line = proc.stdout.readline()
            waiting_line = proc.stdout.readline()
            assert first_line.startswith('Toshy session env ('), first_line
            assert 'waiting for' in waiting_line, waiting_line
            deadline = time.monotonic() + 20
            paused, wchan = False, ''
            while time.monotonic() < deadline:
                paused, wchan = _in_pause(proc.pid)
                if paused:
                    break
                time.sleep(0.01)
            assert paused, f'the waiter was never seen in its pause (wchan {wchan!r})'
            sent_at = time.monotonic()
            os.kill(proc.pid, signal.SIGTERM)
            rest_out, rest_err = proc.communicate(timeout=20)
            took = time.monotonic() - sent_at
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
        calls = world.calls()
    assert proc.returncode == stopped_status, (proc.returncode, rest_out, rest_err)
    # The pauses before the first minute are 0.25 s and 1 s; a trap that waited for the pause
    # to run out would still end well inside 2 s, so the bound is on "not a new look".
    assert took < 2, took
    lines = rest_out.splitlines()
    stopped = [line for line in lines if 'stopped (SIGTERM)' in line]
    assert len(stopped) == 1 and len(lines) == 1, rest_out
    assert "waiting for: XDG_SESSION_TYPE 'wayland' or 'x11' (now 'tty')" in stopped[0], stopped
    assert f'status {stopped_status}' in stopped[0], stopped
    assert rest_err == '', rest_err
    assert calls and all(call == ['show-environment'] for call in calls), calls


def test_unit_counts_the_stopped_status_as_success():
    stopped_status = _stopped_status()
    with open(UNIT_PATH, encoding='utf-8') as unit_file:
        values = [line.strip().partition('=')[2] for line in unit_file
                  if line.startswith('SuccessExitStatus=')]
    assert len(values) == 1, values
    statuses = values[0].split()
    assert str(stopped_status) in statuses and '3' in statuses, statuses
    assert stopped_status not in (0, 1, 2, 3), 'the stopped status must be one of its own'
    assert not [word for word in statuses if word.startswith('SIG') or word == '15'], statuses

# End of file #
