#!/usr/bin/env python3
"""
tests/test_sessmon_logout_linger.py

The session monitor ('scripts/tshysvc-sessmon') at a full logout. With linger
('loginctl enable-linger') the user manager outlives the desktop session, and the units are
enabled for 'default.target' (the manager's start), not for a login; on COSMIC the login
kickstart's autostart entry does not run again at a second login in the same manager. So the
monitor must not stop itself when no session of its user is left: it stops the Toshy units and
the session environment gate, waits for the next login session (one line naming what it waits
for, reminders, a clean end on SIGTERM), and starts what it stopped once that session is
active, so the gate looks at the new session's environment again. A config that comes up
during that wait is stopped too, on the look that sees it.

Stand-ins in a folder of the test's own (the only PATH, with links to a few plain tools):
'loginctl' answers from a timeline of sessions over a clock file; 'systemctl' logs each call
with the clock, keeps the config service's state in a file (with state changes the test sets
for given times) and, asked to stop the monitor's own unit, sends the monitor a SIGTERM as the
real stop would; 'sleep' moves the clock forward and ends the monitor with a SIGTERM to its
exact pid at a set time; 'whoami'. The runtime helper the monitor sources to judge a new
session ('toshy-runtime-env.sh' in the test's HOME) answers "not a gamescope session" and logs
the session asked about. The stop test runs the monitor as a real child with the real 'sleep'
and the real clock, and sends it a real SIGTERM by its exact pid.
"""
__version__ = '20261224'

import os
import sys
import time
import queue
import shutil
import signal
import tempfile
import threading
import subprocess

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir     # noqa: E402

SESSMON_SCRIPT = os.path.join(SHIPPED_DIR, 'scripts', 'tshysvc-sessmon')
TEST_ONLY_WORD = 'yes-in-a-test'
USER_NAME = 'toshytester'
PLAIN_TOOLS = ('cat', 'head', 'cut', 'grep')

COMPANIONS = ['toshy-kwin-dbus.service', 'toshy-cosmic-dbus.service',
              'toshy-polo-dbus.service', 'toshy-wlroots-dbus.service']

# The stops at a logout, in order: the config, the companions, the start notice, the gate.
STOPS = (['stop toshy-config.service'] + [f'stop {unit}' for unit in COMPANIONS] +
         ['stop toshy-start-notice.service', 'stop toshy-session-env.service'])

# The starts when a session is active again: failed companions reset, the companions, then
# the config. They pull the gate in (they want it), which was stopped, so it runs again.
STARTS = (['reset-failed ' + ' '.join(COMPANIONS)] +
          [f'restart {unit}' for unit in COMPANIONS] + ['restart toshy-config.service'])

NO_SESSION_TEXT = 'Could not get properties: Caller does not belong to any known session.'

# The session shown at the clock's time: the timeline's lines are 'from to id active user'
# (from inclusive, to exclusive); only this user's sessions are shown, as 'loginctl
# session-status' run from a user service shows none of another user's (a greeter's).
LOGINCTL_STANDIN = '''#!/bin/sh
echo "$*" >> "$WORLD/loginctl.log"
now=0
[ -f "$WORLD/clock" ] && read -r now < "$WORLD/clock"
shown=''
active=''
while read -r from to sid act owner; do
    [ -n "$from" ] || continue
    [ "$owner" = "toshytester" ] || continue
    if [ "$now" -ge "$from" ] && [ "$now" -lt "$to" ]; then
        shown="$sid"
        active="$act"
    fi
done < "$WORLD/timeline"
case "$1" in
    session-status)
        if [ -n "$shown" ]; then
            echo "$shown - toshytester (1000)"
            exit 0
        fi
        echo "Could not get properties: Caller does not belong to any known session." >&2
        exit 1
        ;;
    show-session)
        if [ -n "$shown" ] && [ "$2" = "$shown" ]; then
            echo "$active"
            exit 0
        fi
        exit 1
        ;;
    list-sessions)
        echo "SESSION  UID USER SEAT TTY"
        while read -r from to sid act owner; do
            [ -n "$from" ] || continue
            if [ "$now" -ge "$from" ] && [ "$now" -lt "$to" ]; then
                echo "$sid 1000 $owner seat0 tty1"
            fi
        done < "$WORLD/timeline"
        exit 0
        ;;
esac
exit 1
'''

# Logs '<clock> <arguments>'. Config state changes the test set ('config_events': lines 'time
# state') are applied once each when the clock has reached them. 'stop' and 'restart' of the
# config change its state (a failed one stays failed on a stop, as systemd keeps it; another
# one gets the state in 'stop_result', 'inactive' unless the test says otherwise); a stop of
# the monitor's own unit ends the monitor with a SIGTERM, as the real stop job would.
SYSTEMCTL_STANDIN = '''#!/bin/sh
now=0
[ -f "$WORLD/clock" ] && read -r now < "$WORLD/clock"
echo "$now $*" >> "$WORLD/systemctl.log"
if [ -f "$WORLD/config_events" ]; then
    applied=0
    [ -f "$WORLD/events_applied" ] && read -r applied < "$WORLD/events_applied"
    index=0
    while read -r at new_state; do
        [ -n "$at" ] || continue
        index=$((index + 1))
        if [ "$index" -gt "$applied" ] && [ "$now" -ge "$at" ]; then
            echo "$new_state" > "$WORLD/config_state"
            echo "$index" > "$WORLD/events_applied"
            applied="$index"
        fi
    done < "$WORLD/config_events"
fi
verb=''
units=''
for word in "$@"; do
    case "$word" in
        --user|--no-block) ;;
        *)  if [ -z "$verb" ]; then verb="$word"; else units="$units $word"; fi ;;
    esac
done
units="${units# }"
read -r state < "$WORLD/config_state"
case "$verb" in
    is-active)
        if [ "$units" = "toshy-config.service" ]; then
            echo "$state"
            [ "$state" = "active" ] && exit 0
            exit 3
        fi
        echo "inactive"
        exit 3
        ;;
    stop)
        if [ "$units" = "toshy-config.service" ] && [ "$state" != "failed" ]; then
            cat "$WORLD/stop_result" > "$WORLD/config_state"
        fi
        if [ "$units" = "toshy-session-monitor.service" ]; then
            kill -TERM "$(cat "$WORLD/monitor.pid")"
        fi
        exit 0
        ;;
    restart|start)
        [ "$units" = "toshy-config.service" ] && echo "active" > "$WORLD/config_state"
        exit 0
        ;;
esac
exit 0
'''

# Moves the clock forward by a whole-second argument (the monitor's half-second pauses count
# as none); at the clock's end ('end_at') it ends the monitor with a SIGTERM to its pid.
SLEEP_STANDIN = '''#!/bin/sh
echo "$1" >> "$WORLD/sleep.log"
read -r now < "$WORLD/clock"
case "$1" in
    *[!0-9]*|'') add=0 ;;
    *)          add="$1" ;;
esac
now=$((now + add))
echo "$now" > "$WORLD/clock"
read -r end_at < "$WORLD/end_at"
if [ "$now" -ge "$end_at" ]; then
    kill -TERM "$(cat "$WORLD/monitor.pid")"
fi
exit 0
'''

WHOAMI_STANDIN = '#!/bin/sh\necho toshytester\n'

# The runtime helper the monitor sources to ask whether a new display session is a gamescope
# session: never one here; the session asked about is logged.
RUNTIME_HELPER_STANDIN = '''toshy_gamescope_session() {
    echo "$2" >> "$WORLD/gamescope.log"
    echo "session '$2': Desktop 'COSMIC', not gamescope"
    return 1
}
'''


class _LogoutWorld:
    """A folder with 'bin/' (the stand-ins, the only PATH), 'runtime/' (XDG_RUNTIME_DIR, with
    the monitor's start marker, so its first-start pause is skipped), 'home/' (HOME, with the
    runtime helper stand-in), the clock and the timeline."""

    def __init__(self, timeline, end_at, clock_start=100, config_state='active',
                 config_events=(), fake_sleep=True, stop_result='inactive'):
        self.root = tempfile.mkdtemp(prefix='toshy_test_sessmon_logout_')
        for name in ('bin', 'runtime'):
            os.makedirs(os.path.join(self.root, name))
        make_program_dir(self.path('home', '.config', 'toshy'))
        os.chmod(self.path('runtime'), 0o700)
        open(self.path('runtime', 'toshy-service-sessmon.start'), 'w').close()
        tools = [('loginctl', LOGINCTL_STANDIN), ('systemctl', SYSTEMCTL_STANDIN),
                 ('whoami', WHOAMI_STANDIN)]
        if fake_sleep:
            tools.append(('sleep', SLEEP_STANDIN))
        link_names = PLAIN_TOOLS if fake_sleep else PLAIN_TOOLS + ('sleep',)
        for tool_name in link_names:
            tool_path = shutil.which(tool_name, path='/usr/bin:/bin')
            assert tool_path, tool_name
            os.symlink(tool_path, self.path('bin', tool_name))
        for tool_name, text in tools:
            self.write(os.path.join('bin', tool_name), text)
            os.chmod(self.path('bin', tool_name), 0o755)
        self.write(os.path.join('home', '.config', 'toshy', 'scripts', 'toshy-runtime-env.sh'),
                   RUNTIME_HELPER_STANDIN)
        self.write('timeline', ''.join(f'{start} {stop} {sid} {active} {owner}\n'
                                       for start, stop, sid, active, owner in timeline))
        self.write('clock', f'{clock_start}\n')
        self.write('end_at', f'{end_at}\n')
        self.write('config_state', f'{config_state}\n')
        self.write('stop_result', f'{stop_result}\n')
        self.write('config_events', ''.join(f'{at} {state}\n' for at, state in config_events))
        self.fake_sleep = fake_sleep

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def write(self, name, text):
        with open(self.path(name), 'w', encoding='utf-8') as out_file:
            out_file.write(text)

    def env(self):
        environ = {'PATH': self.path('bin'), 'HOME': self.path('home'), 'WORLD': self.root,
                   'XDG_RUNTIME_DIR': self.path('runtime'), 'LANG': 'C.UTF-8'}
        if self.fake_sleep:
            environ['TOSHY_SESSMON_TEST_ONLY'] = TEST_ONLY_WORD
            environ['TOSHY_SESSMON_TEST_CLOCK'] = self.path('clock')
        return environ

    def start(self):
        proc = subprocess.Popen(['/bin/bash', SESSMON_SCRIPT], env=self.env(), cwd=self.root,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        self.write('monitor.pid', f'{proc.pid}\n')
        return proc

    def run(self, timeout=180):
        """Run the monitor to its end; returns (status, its SESSMON_SVC lines, all output)."""
        proc = self.start()
        try:
            out, err = proc.communicate(timeout=timeout)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
        said = [line for line in out.splitlines() if line.startswith('SESSMON_SVC:')]
        return proc.returncode, said, out + err

    def lines_of(self, name):
        log_path = self.path(name)
        if not os.path.exists(log_path):
            return []
        with open(log_path, encoding='utf-8') as log_file:
            return log_file.read().split('\n')[:-1]

    def changes(self):
        """[(clock, 'verb units')] of the state-changing 'systemctl' calls, '--user' and
        '--no-block' left out."""
        found = []
        for line in self.lines_of('systemctl.log'):
            clock, _, rest = line.partition(' ')
            words = [word for word in rest.split() if word not in ('--user', '--no-block')]
            if words[:1] in (['stop'], ['start'], ['restart'], ['reset-failed']):
                found.append((int(clock), ' '.join(words)))
        return found

    def close(self):
        shutil.rmtree(self.root, ignore_errors=True)


def _session(start, stop, sid, active='yes', owner=USER_NAME):
    return (start, stop, sid, active, owner)


def _left_line(config_state):
    return (f"SESSMON_SVC: No login session of user '{USER_NAME}' is left: 'loginctl "
            f"session-status' shows none ('{NO_SESSION_TEXT}'). Waiting for the next one, "
            f"looking again every 2 s with no time limit. 'toshy-config.service' is now "
            f"'{config_state}'; if it comes up meanwhile, the monitor stops it. What the "
            "monitor stopped starts again when a session is active, unless the config is "
            "'failed' then.")


def _stop_line(config_state):
    return (f"SESSMON_SVC: Stopping config service because it is '{config_state}' while no "
            f"login session of user '{USER_NAME}' is shown")


LEFT_STOPPED = _left_line('inactive')
STOP_LINE = _stop_line('active')


def _still_line(seconds):
    return (f"SESSMON_SVC: Still waiting after {seconds} s for a login session of user "
            f"'{USER_NAME}' ('{NO_SESSION_TEXT}').")


def _appeared_line(seconds):
    return (f"SESSMON_SVC: A login session of user '{USER_NAME}' appeared after {seconds} s; "
            "watching it now.")


def _at(changes, clock):
    return [change for when, change in changes if when == clock]


def test_logout_with_linger_then_a_new_session():
    """Session 'c4' until 140, then only the greeter's session (another user's) for 40 s,
    then session 'c7': the units and the gate are stopped once at the logout, the monitor
    stays alive and says what it waits for, and when 'c7' is active it starts what it stopped
    once, companions first and the config last, the gate having been stopped so it runs
    again. The monitor's own unit is never stopped, and 'c7' is judged once."""
    world = _LogoutWorld([_session(100, 140, 'c4'),
                          _session(140, 180, 'c1', owner='greeter'),
                          _session(180, 900, 'c7')], end_at=200)
    try:
        status, said, output = world.run()
        changes = world.changes()
        sleeps = world.lines_of('sleep.log')
        judged = world.lines_of('gamescope.log')
        final_state = world.lines_of('config_state')
    finally:
        world.close()
    assert status in (143, -15), (status, output)
    assert said == [STOP_LINE, LEFT_STOPPED, _still_line(30), _appeared_line(40)], said
    assert changes == ([(140, change) for change in STOPS] +
                       [(180, change) for change in STARTS]), changes
    assert 'stop toshy-session-monitor.service' not in [change for _, change in changes]
    # The first-start pause, the watch loop's looks, the wait's (all 2 s), the watch loop's.
    assert set(sleeps) <= {'2', '0.5'}, sleeps
    assert judged == ['c4', 'c7'], judged
    assert final_state == ['active'], final_state


def test_logout_without_linger_ends_in_the_wait():
    """No linger: the user manager stops the monitor at the logout. The monitor has stopped
    the units and the gate and sits in its wait when the stop (SIGTERM) comes; it ends at once
    with status 0 and its 'stopped' line, and nothing is started."""
    world = _LogoutWorld([_session(100, 140, 'c4')], end_at=146)
    try:
        status, said, output = world.run()
        changes = world.changes()
    finally:
        world.close()
    assert status == 0, (status, output)
    assert said == [STOP_LINE, LEFT_STOPPED,
                    f"SESSMON_SVC: Stopped (SIGTERM) after 6 s while waiting for a login "
                    f"session of user '{USER_NAME}'."], said
    assert changes == [(140, change) for change in STOPS], changes


def test_config_failed_or_stopped_before_the_logout():
    """A config failed (or stopped by hand, without the monitor) before the logout: the
    monitor did not stop it, so it stops nothing at the logout, names the state in its wait
    line, and starts nothing at the next session. Reviving a failed config is the login kickstart's."""
    for state in ('failed', 'inactive'):
        world = _LogoutWorld([_session(100, 140, 'c4'), _session(166, 900, 'c9')],
                             end_at=180, config_events=[(120, state)])
        try:
            status, said, output = world.run()
            changes = world.changes()
            final_state = world.lines_of('config_state')
        finally:
            world.close()
        assert status in (143, -15), (state, status, output)
        assert said == [_left_line(state), _appeared_line(26)], (state, said)
        assert changes == [], (state, changes)
        assert final_state == [state], (state, final_state)


def test_config_still_starting_at_the_logout():
    """A config that is still starting (or reloading) when the last session ends: the watch
    loop leaves it alone while the session is there, but at the logout the monitor stops it
    with the rest and starts it again at the next session."""
    for state, next_start, next_sid in (('activating', 160, 'c9'), ('reloading', 152, 'c5')):
        world = _LogoutWorld([_session(100, 140, 'c4'), _session(next_start, 900, next_sid)],
                             end_at=next_start + 12, config_events=[(124, state)])
        try:
            status, said, output = world.run()
            changes = world.changes()
            final_state = world.lines_of('config_state')
        finally:
            world.close()
        assert status in (143, -15), (state, status, output)
        assert said == [_stop_line(state), LEFT_STOPPED,
                        _appeared_line(next_start - 140)], (state, said)
        assert changes == ([(140, change) for change in STOPS] +
                           [(next_start, change) for change in STARTS]), (state, changes)
        assert final_state == ['active'], (state, final_state)


def _wait_round(config_events, next_start, **world_options):
    """A logout at 140 and a new session 'c9' from 'next_start'; returns (the monitor's
    lines, the changes, the config's final state)."""
    world = _LogoutWorld([_session(100, 140, 'c4'), _session(next_start, 9000, 'c9')],
                         end_at=next_start + 14, config_events=config_events, **world_options)
    try:
        status, said, output = world.run()
        changes = world.changes()
        final_state = world.lines_of('config_state')
    finally:
        world.close()
    assert status in (143, -15), (status, output)
    return said, changes, final_state


def test_queued_config_comes_up_during_the_wait():
    """A config inactive at the logout (its start queued behind the session environment gate)
    that comes up during the wait is stopped on the look that sees it, and started again at
    the next session."""
    said, changes, final_state = _wait_round([(131, 'inactive'), (149, 'active')], 164)
    assert said == [LEFT_STOPPED, _stop_line('active'), _appeared_line(24)], said
    assert changes == ([(150, change) for change in STOPS] +
                       [(164, change) for change in STARTS]), changes
    assert final_state == ['active'], final_state


def test_config_restarting_at_the_logout():
    """A config that is 'deactivating' at the logout and comes back ('Restart=always') is
    stopped in the wait, while it is still starting, and started at the next session."""
    said, changes, final_state = _wait_round([(139, 'deactivating'), (145, 'activating')], 158)
    assert said == [_left_line('deactivating'), _stop_line('activating'),
                    _appeared_line(18)], said
    assert changes == ([(146, change) for change in STOPS] +
                       [(158, change) for change in STARTS]), changes
    assert final_state == ['active'], final_state


def test_config_started_late_in_a_long_wait():
    """The monitor stops the config at the logout; something starts it 13 minutes later and,
    after a gap, once more. Each start is stopped within one look and logged, and the next
    session starts the services once."""
    said, changes, final_state = _wait_round([(921, 'active'), (935, 'reloading')], 960)
    assert said == [STOP_LINE, LEFT_STOPPED, _still_line(30), _still_line(120),
                    _still_line(720), _stop_line('active'), _stop_line('reloading'),
                    _appeared_line(820)], said
    assert changes == ([(140, change) for change in STOPS] +
                       [(922, change) for change in STOPS] +
                       [(936, change) for change in STOPS] +
                       [(960, change) for change in STARTS]), changes
    assert final_state == ['active'], final_state


def test_config_failing_at_the_logout_stays_failed():
    """A config that is ending at the logout and turns 'failed' in the wait is left alone: no
    stop, and no start at the next session."""
    said, changes, final_state = _wait_round([(140, 'deactivating'), (147, 'failed')], 176)
    assert said == [_left_line('deactivating'), _still_line(30), _appeared_line(36)], said
    assert changes == [], changes
    assert final_state == ['failed'], final_state


def test_stop_that_ends_in_failed():
    """A stop, at the logout or in the wait, that leaves the config 'failed' is not repeated,
    and the next session does not start the config (as before the wait existed)."""
    for events, stop_at, lines in (
            ([], 140, [STOP_LINE, _left_line('failed')]),
            ([(127, 'inactive'), (151, 'active')], 152, [LEFT_STOPPED, STOP_LINE])):
        said, changes, final_state = _wait_round(events, 162, stop_result='failed')
        assert said == lines + [_appeared_line(22)], (stop_at, said)
        assert changes == [(stop_at, change) for change in STOPS], (stop_at, changes)
        assert final_state == ['failed'], (stop_at, final_state)


def test_stop_that_does_not_hold():
    """A config that is up again on every look is stopped on every look, but the log names
    it only at the first look of the wait and with the reminders."""
    said, changes, _ = _wait_round([], 184, stop_result='active')
    assert said == [STOP_LINE, _left_line('active'), STOP_LINE, STOP_LINE, _still_line(30),
                    _appeared_line(44)], said
    config_stops = [when for when, change in changes if change == STOPS[0]]
    assert config_stops == list(range(140, 184, 2)), config_stops


def test_ssh_session_left():
    """The desktop session ends while an ssh session of the user is open, and logind shows
    the ssh session: it is a login session to the monitor, as before. No wait, no stop of the
    units or of the monitor; the new session is judged once."""
    world = _LogoutWorld([_session(100, 140, 'c4'), _session(140, 900, '31')], end_at=170)
    try:
        status, said, output = world.run()
        changes = world.changes()
        judged = world.lines_of('gamescope.log')
    finally:
        world.close()
    assert status in (143, -15), (status, output)
    assert said == [], said
    assert changes == [], changes
    assert judged == ['c4', '31'], judged


def test_greeter_while_the_session_is_inactive():
    """A switch to another user: this user's session stays, inactive, while the greeter and
    the other user use the seat. The monitor stops the units for the inactive session (not as
    a logout: no wait, no wait line) and starts them when it is active again."""
    world = _LogoutWorld([_session(100, 130, 'c4'),
                          _session(130, 150, 'c4', active='no'),
                          _session(130, 150, 'c1', owner='greeter'),
                          _session(150, 900, 'c4')], end_at=160)
    try:
        status, said, output = world.run()
        changes = world.changes()
    finally:
        world.close()
    assert status in (143, -15), (status, output)
    assert said == ['SESSMON_SVC: Stopping config service because session is inactive'], said
    stops = STOPS[:]
    assert _at(changes, 130) == stops, changes
    assert _at(changes, 150) == STARTS, changes
    assert len(changes) == len(STOPS) + len(STARTS), changes


def test_three_logouts_in_one_monitor():
    """Three logouts and logins in one monitor process, the session ids out of order. The
    second logout is a short one (4 s); before the third, the session goes inactive first
    (another user on the seat), so the units are already stopped when the user logs out, and
    the third wait runs past 2 minutes. Each round stops once and starts once, each wait
    counts its own reminders from its own start, the looks stay 2 s apart after 2 minutes,
    and nothing is started twice."""
    world = _LogoutWorld([_session(100, 130, 'c4'),
                          _session(150, 200, 'c9'),
                          _session(204, 240, 'c7'),
                          _session(240, 250, 'c7', active='no'),
                          _session(240, 250, 'c2', owner='greeter'),
                          _session(390, 900, 'c12')], end_at=410)
    try:
        status, said, output = world.run()
        changes = world.changes()
        sleeps = world.lines_of('sleep.log')
        judged = world.lines_of('gamescope.log')
    finally:
        world.close()
    assert status in (143, -15), (status, output)
    assert said == [
        STOP_LINE, LEFT_STOPPED, _appeared_line(20),
        STOP_LINE, LEFT_STOPPED, _appeared_line(4),
        'SESSMON_SVC: Stopping config service because session is inactive',
        LEFT_STOPPED, _still_line(30), _still_line(120), _appeared_line(140)], said
    assert changes == ([(130, change) for change in STOPS] +
                       [(150, change) for change in STARTS] +
                       [(200, change) for change in STOPS] +
                       [(204, change) for change in STARTS] +
                       [(240, change) for change in STOPS] +
                       [(390, change) for change in STARTS]), changes
    assert '5' not in sleeps, sleeps
    assert judged == ['c4', 'c9', 'c7', 'c12'], judged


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


def _line_reader(stream):
    """A queue that a thread fills with the lines of 'stream' (None at its end), so that a
    test can wait for a line with a time limit instead of hanging on a monitor that never
    prints it."""
    lines = queue.Queue()

    def pump():
        for line in stream:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=pump, daemon=True).start()
    return lines


def _next_line(lines, deadline):
    try:
        return lines.get(timeout=max(0.0, deadline - time.monotonic())) or ''
    except queue.Empty:
        return ''


def test_stop_during_the_wait_after_a_logout():
    """A real child with the real 'sleep' and clock: a session first, then the test ends it
    (the stand-ins' clock file moves past it). The monitor stops the units, prints its wait
    line, and a real SIGTERM to its exact pid while it sits in a pause of that wait ends it at
    once with status 0, one 'stopped' line, and its pause gone with it."""
    world = _LogoutWorld([_session(0, 10, 'c4')], end_at=10 ** 9, clock_start=0,
                         fake_sleep=False)
    proc = world.start()
    lines = _line_reader(proc.stdout)
    try:
        deadline = time.monotonic() + 30
        version_line = _next_line(lines, deadline)
        assert version_line.startswith('Toshy Session Monitor Service Version:'), version_line
        # Watching: wait for the first look at the config's state, then end the session while
        # the monitor sits in its watch loop's pause, so that the next round of looks sees
        # the session gone from its first look on.
        while time.monotonic() < deadline and not world.lines_of('systemctl.log'):
            time.sleep(0.05)
        assert world.lines_of('systemctl.log'), 'the monitor never looked at the config'
        watch_pause = None
        while time.monotonic() < deadline and watch_pause is None:
            watch_pause = _pause_child(proc.pid)
            time.sleep(0.01)
        assert watch_pause, 'the monitor was never seen in a pause of its watch loop'
        world.write('clock', '20\n')
        stop_line = _next_line(lines, deadline)
        left_line = _next_line(lines, deadline)
        assert stop_line.rstrip('\n') == STOP_LINE, stop_line
        assert left_line.rstrip('\n') == LEFT_STOPPED, left_line
        first_pause = None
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
        proc.wait(timeout=20)
        took = time.monotonic() - sent_at
        rest_lines = []
        while True:
            line = _next_line(lines, time.monotonic() + 5)
            if not line:
                break
            rest_lines.append(line)
        rest_out = ''.join(rest_lines)
        rest_err = proc.stderr.read()
        pause_deadline = time.monotonic() + 5
        while time.monotonic() < pause_deadline and not _gone(pause):
            time.sleep(0.02)
        pause_gone = _gone(pause)
        changes = world.changes()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
        world.close()
    assert proc.returncode == 0, (proc.returncode, rest_out, rest_err)
    assert took < 1.0, took
    stopped = [line for line in rest_out.splitlines() if 'Stopped (SIGTERM)' in line]
    assert len(stopped) == 1 and stopped[0].endswith(
        f"s while waiting for a login session of user '{USER_NAME}'."), rest_out
    assert pause_gone, 'the pause outlived the monitor'
    assert [change for _, change in changes] == STOPS, changes

# End of file #
