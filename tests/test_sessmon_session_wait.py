#!/usr/bin/env python3
"""
tests/test_sessmon_session_wait.py

The session monitor's wait for a login session ('scripts/tshysvc-sessmon'). A lingering user
manager starts the monitor at boot, before anyone logs in, when 'loginctl session-status' has
no session to show. The monitor waits for one with no time limit: a look every 2 s, every 5 s
after 2 minutes, one line at the start naming what it waits for, reminders after 30 s and
2 minutes and then every 10 minutes, one line when a session appears, and a clean end at once
on a stop. Only a missing 'loginctl' (or 'systemctl') is an exit for good.

Stand-ins in a folder of the test's own: 'loginctl' (no session until a set time on the clock,
then one), 'systemctl', 'whoami', and for the simulated time a 'sleep' that moves a clock file
forward (the monitor reads it with TOSHY_SESSMON_TEST_ONLY set) and ends the monitor with a
SIGTERM to its exact pid at its first pause after the wait. The stop test runs the monitor
as a real child with the real clock and the real 'sleep', and sends it a real SIGTERM.
"""
__version__ = '20261224'

import os
import sys
import time
import shutil
import signal
import tempfile
import subprocess

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

SESSMON_SCRIPT = os.path.join(SHIPPED_DIR, 'scripts', 'tshysvc-sessmon')
TEST_ONLY_WORD = 'yes-in-a-test'
CLOCK_START = 37

# No session until the clock (whole seconds in '$WORLD/clock', or the real time when there is
# no clock file) reaches the number in '$WORLD/appear_at' ('never' for no session at all).
LOGINCTL_STANDIN = '''#!/bin/sh
echo "$*" >> "$WORLD/loginctl.log"
appear_at="$(cat "$WORLD/appear_at")"
now=0
[ -f "$WORLD/clock" ] && read -r now < "$WORLD/clock"
if [ "$1" = "session-status" ]; then
    if [ "$appear_at" != "never" ] && [ "$now" -ge "$appear_at" ]; then
        echo "c4 - toshytester (1000)"
        exit 0
    fi
    echo "Could not get properties: Caller does not belong to any known session." >&2
    exit 1
fi
exit 1
'''

# Moves the clock forward by its argument; from its second call on, a pause that starts with
# the session there ends the monitor (its first pause in the watching loop).
SLEEP_STANDIN = '''#!/bin/sh
echo "$1" >> "$WORLD/sleep.log"
read -r now < "$WORLD/clock"
calls=$(cat "$WORLD/sleep.count" 2>/dev/null || echo 0)
echo $((calls + 1)) > "$WORLD/sleep.count"
appear_at="$(cat "$WORLD/appear_at")"
if [ "$calls" -ge 1 ] && [ "$appear_at" != "never" ] && [ "$now" -ge "$appear_at" ]; then
    kill -TERM "$(cat "$WORLD/monitor.pid")"
    exit 0
fi
echo $((now + $1)) > "$WORLD/clock"
'''

SYSTEMCTL_STANDIN = '#!/bin/sh\necho "$*" >> "$WORLD/systemctl.log"\nexit 3\n'
WHOAMI_STANDIN = '#!/bin/sh\necho toshytester\n'


class _MonitorWorld:
    """A folder with 'bin/' (the stand-ins), 'runtime/' (XDG_RUNTIME_DIR, holding the
    monitor's start marker, so its first-start pause is skipped) and the clock."""

    def __init__(self, appear_at, with_loginctl=True, fake_sleep=True):
        self.root = tempfile.mkdtemp(prefix='toshy_test_sessmon_wait_')
        for name in ('bin', 'runtime', 'home'):
            os.makedirs(os.path.join(self.root, name))
        os.chmod(os.path.join(self.root, 'runtime'), 0o700)
        open(os.path.join(self.root, 'runtime', 'toshy-service-sessmon.start'), 'w').close()
        tools = [('systemctl', SYSTEMCTL_STANDIN), ('whoami', WHOAMI_STANDIN)]
        if with_loginctl:
            tools.append(('loginctl', LOGINCTL_STANDIN))
        if fake_sleep:
            tools.append(('sleep', SLEEP_STANDIN))
            for tool_name in ('cat',):
                os.symlink(shutil.which(tool_name, path='/usr/bin:/bin'),
                           os.path.join(self.root, 'bin', tool_name))
            with open(self.path('clock'), 'w', encoding='utf-8') as clock_file:
                clock_file.write(f'{CLOCK_START}\n')
        for tool_name, text in tools:
            with open(self.path('bin', tool_name), 'w', encoding='utf-8') as tool_file:
                tool_file.write(text)
            os.chmod(self.path('bin', tool_name), 0o755)
        with open(self.path('appear_at'), 'w', encoding='utf-8') as appear_file:
            appear_file.write('never\n' if appear_at is None else f'{CLOCK_START + appear_at}\n')
        self.fake_sleep = fake_sleep

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def env(self):
        path = self.path('bin') if self.fake_sleep else f"{self.path('bin')}:/usr/bin:/bin"
        environ = {'PATH': path, 'HOME': self.path('home'), 'WORLD': self.root,
                   'XDG_RUNTIME_DIR': self.path('runtime'), 'LANG': 'C.UTF-8'}
        if self.fake_sleep:
            environ['TOSHY_SESSMON_TEST_ONLY'] = TEST_ONLY_WORD
            environ['TOSHY_SESSMON_TEST_CLOCK'] = self.path('clock')
        return environ

    def run(self, timeout=180):
        """Run the monitor to its end; returns (status, stdout lines, stderr)."""
        proc = subprocess.Popen(['/bin/bash', SESSMON_SCRIPT], env=self.env(), cwd=self.root,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        with open(self.path('monitor.pid'), 'w', encoding='utf-8') as pid_file:
            pid_file.write(f'{proc.pid}\n')
        try:
            out, err = proc.communicate(timeout=timeout)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
        return proc.returncode, out.splitlines(), err

    def lines_of(self, name):
        log_path = self.path(name)
        if not os.path.exists(log_path):
            return []
        with open(log_path, encoding='utf-8') as log_file:
            return log_file.read().split('\n')[:-1]

    def close(self):
        shutil.rmtree(self.root, ignore_errors=True)


def _wait_lines(lines):
    return [line for line in lines if line.startswith('SESSMON_SVC:')]


def test_waits_fifteen_minutes_for_a_session():
    """No session for 900 simulated seconds, then one: no exit, a look every 2 s for 2
    minutes and every 5 s after, the start line, reminders at 30 s, 2 minutes and 12 minutes,
    and one line when the session appears. The monitor then goes on to its watching loop."""
    world = _MonitorWorld(appear_at=2 + 900)
    try:
        status, lines, err = world.run()
        sleeps = world.lines_of('sleep.log')
        looks = world.lines_of('loginctl.log')
    finally:
        world.close()
    assert status in (143, -15), (status, lines, err)
    said = _wait_lines(lines)
    assert said == [
        "SESSMON_SVC: Waiting for a login session of user 'toshytester': 'loginctl "
        "session-status' shows none yet ('Could not get properties: Caller does not belong to "
        "any known session.'). Looking again every 2 s (every 5 s after 120 s), with no time "
        "limit; the monitor starts watching when one appears.",
        "SESSMON_SVC: Still waiting after 30 s for a login session of user 'toshytester' "
        "('Could not get properties: Caller does not belong to any known session.').",
        "SESSMON_SVC: Still waiting after 120 s for a login session of user 'toshytester' "
        "('Could not get properties: Caller does not belong to any known session.').",
        "SESSMON_SVC: Still waiting after 720 s for a login session of user 'toshytester' "
        "('Could not get properties: Caller does not belong to any known session.').",
        "SESSMON_SVC: A login session of user 'toshytester' appeared after 900 s; watching "
        "it now."], said
    # The first-start pause, 60 looks 2 s apart, 156 looks 5 s apart, the watching loop's.
    assert sleeps == ['2'] + ['2'] * 60 + ['5'] * 156 + ['2'], (len(sleeps), sleeps[:3])
    assert looks.count('session-status') == 1 + 60 + 156, looks.count('session-status')


def test_session_at_once():
    """A session there at the first look: no wait line, straight to the watching loop."""
    world = _MonitorWorld(appear_at=0)
    try:
        status, lines, err = world.run()
        sleeps = world.lines_of('sleep.log')
    finally:
        world.close()
    assert status in (143, -15), (status, lines, err)
    assert _wait_lines(lines) == [], lines
    assert sleeps == ['2', '2'], sleeps


def test_loginctl_missing():
    """No 'loginctl' at all: the exit for good, at once, with its line."""
    world = _MonitorWorld(appear_at=None, with_loginctl=False)
    try:
        status, lines, err = world.run(timeout=30)
        sleeps = world.lines_of('sleep.log')
    finally:
        world.close()
    assert status == 1, (status, lines, err)
    assert lines[-1] == ('The "loginctl" command is not available. Toshy session monitor will '
                         'not work here.'), lines
    assert sleeps == [], sleeps


def _pause_child(pid):
    """The pid of the monitor's pause ('sleep', its only child) while the monitor sits in
    'wait', or None."""
    try:
        with open(f'/proc/{pid}/task/{pid}/children', encoding='utf-8') as children_file:
            children = children_file.read().split()
        if len(children) != 1:
            return None
        with open(f'/proc/{children[0]}/comm', encoding='utf-8') as comm_file:
            comm = comm_file.read().strip()
        with open(f'/proc/{pid}/stat', encoding='utf-8') as stat_file:
            state = stat_file.read().rsplit(')', 1)[1].split()[0]
    except OSError:
        return None
    return int(children[0]) if comm == 'sleep' and state == 'S' else None


def _gone(pid):
    try:
        with open(f'/proc/{pid}/stat', encoding='utf-8') as stat_file:
            return stat_file.read().rsplit(')', 1)[1].split()[0] == 'Z'
    except OSError:
        return True


def test_stop_during_the_wait_ends_clean():
    """A real SIGTERM to the monitor's exact pid while it sits in a pause of its wait: it ends
    at once (not after the pause) with status 0 and one line naming what it waited for, and
    its pause ends with it."""
    world = _MonitorWorld(appear_at=None, fake_sleep=False)
    proc = subprocess.Popen(['/bin/bash', SESSMON_SCRIPT], env=world.env(), cwd=world.root,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
    try:
        version_line = proc.stdout.readline()
        waiting_line = proc.stdout.readline()
        assert version_line.startswith('Toshy Session Monitor Service Version:'), version_line
        assert 'Waiting for a login session' in waiting_line, waiting_line
        # A fresh pause: the 2 s of a new 'sleep' are still ahead when the stop comes.
        first_pause = None
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and first_pause is None:
            first_pause = _pause_child(proc.pid)
            time.sleep(0.01)
        assert first_pause, 'the monitor was never seen in a pause of its wait'
        pause = first_pause
        while time.monotonic() < deadline and pause == first_pause:
            pause = _pause_child(proc.pid) or first_pause
            time.sleep(0.01)
        assert pause and pause != first_pause, 'no second pause seen'
        sent_at = time.monotonic()
        os.kill(proc.pid, signal.SIGTERM)
        rest_out, rest_err = proc.communicate(timeout=20)
        took = time.monotonic() - sent_at
        pause_deadline = time.monotonic() + 5
        while time.monotonic() < pause_deadline and not _gone(pause):
            time.sleep(0.02)
        pause_gone = _gone(pause)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
        world.close()
    assert proc.returncode == 0, (proc.returncode, rest_out, rest_err)
    assert took < 1.0, took
    stopped = [line for line in rest_out.splitlines() if 'Stopped (SIGTERM)' in line]
    assert len(stopped) == 1 and stopped[0].endswith(
        "s while waiting for a login session of user 'toshytester'."), rest_out
    assert pause_gone, 'the pause outlived the monitor'

# End of file #
