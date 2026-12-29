#!/usr/bin/env python3
"""
tests/test_sessmon_seatless_login.py

The session monitor ('scripts/tshysvc-sessmon') beside logins that have no seat: ssh, and remote
desktops such as xrdp and VNC. When the desktop session ends, logind shows such a login as the
user's session and calls it active at all times; a monitor that believed it would leave the
keymapper on the keyboards at the login screen. It can also show such a login while a session at
the machine is running (a compositor started from a text console after the ssh login), and then
the keymapper must stay.

It counts as a logout only when the monitor has seen a session at a seat before. A desktop without a
seat, started over ssh and used through virtual keyboards, keeps Toshy until then.

The world is the one of 'test_sessmon_logout_linger.py' with a 'loginctl' of its own. The test
says which session logind shows as the user's at which time ('shown'), and which sessions of the
user there are, with their seat, state and 'Active' ('sessions').
"""
__version__ = '20261229'

import os
import sys

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.test_sessmon_logout_linger import (                  # noqa: E402
    _LogoutWorld, STARTS, STOPS, _at)

END = 9000
INACTIVE_LINE = 'SESSMON_SVC: Stopping config service because session is inactive'
SEATLESS_LINE = ('SESSMON_SVC: Stopping config service because only a login without a seat is '
                 "left (ssh or a remote desktop). If that one needs Toshy, run "
                 "'toshy-services-restart' in it.")

# Properties come in logind's order, whatever the order they are asked in. 'broken' holds lines
# 'from to what': 'show-user' fails, 'no-sessions' (its answer is empty), or 'gone <id>' and
# 'bare <id>' (the 'show-session' of that id fails, or answers without a seat line), or
# 'leaving <id>' (that session ends just before its 'show-session': it fails, and later lists do
# not have it), or 'mute <id>' (its 'show-session' fails, and later lists are empty).
LOGINCTL_STANDIN = '''#!/bin/sh
read -r now < "$WORLD/clock"
echo "$now $*" >> "$WORLD/loginctl.log"
during() { [ "$now" -ge "$1" ] && [ "$now" -lt "$2" ]; }
broken() {
    while read -r from to what; do
        during "$from" "$to" && [ "$what" = "$1" ] && return 0
    done < "$WORLD/broken"
    return 1
}
case "$1" in
    show-user)
        [ "$2" = "toshytester" ] || exit 1
        if [ "$4" = "Display" ]; then
            while read -r from to sid; do
                during "$from" "$to" && echo "$sid" && exit 0
            done < "$WORLD/shown"
            echo
            exit 0
        fi
        broken show-user && exit 1
        broken no-sessions && echo && exit 0
        [ -f "$WORLD/muted" ] && broken "$(cat "$WORLD/muted")" && echo && exit 0
        ids=''
        while read -r from to sid seat state active; do
            [ -f "$WORLD/left-$sid" ] && continue
            during "$from" "$to" && ids="$ids$sid "
        done < "$WORLD/sessions"
        echo "${ids% }"
        exit 0
        ;;
    show-session)
        broken "gone $2" && exit 1
        broken "mute $2" && echo "mute $2" > "$WORLD/muted" && exit 1
        broken "leaving $2" && : > "$WORLD/left-$2"
        [ -f "$WORLD/left-$2" ] && exit 1
        while read -r from to sid seat state active; do
            during "$from" "$to" && [ "$sid" = "$2" ] || continue
            [ "$seat" = "none" ] && seat=''
            case "$*" in *"-p Seat"*) broken "bare $2" || echo "Seat=$seat" ;; esac
            case "$*" in *"-p Active"*) echo "Active=$active" ;; esac
            case "$*" in *"-p State"*) echo "State=$state" ;; esac
            exit 0
        done < "$WORLD/sessions"
        exit 1
        ;;
esac
exit 1
'''


def _desktop(start, stop, sid, state='active'):
    return (start, stop, sid, 'seat0', state, 'yes' if state == 'active' else 'no')


def _seatless(start, stop, sid, state='active'):
    return (start, stop, sid, 'none', state, 'yes')


def _run(shown, sessions, end_at, broken=(), **world_options):
    """Returns (the monitor's lines, the changes, the 'loginctl' calls, the sessions judged)."""
    world = _LogoutWorld([], end_at=end_at, **world_options)
    try:
        world.write(os.path.join('bin', 'loginctl'), LOGINCTL_STANDIN)
        for name, rows in (('shown', shown), ('sessions', sessions), ('broken', broken)):
            world.write(name, ''.join(' '.join(map(str, row)) + '\n' for row in rows))
        status, said, output = world.run()
        found = (said, world.changes(), world.lines_of('loginctl.log'),
                 world.lines_of('gamescope.log'))
    finally:
        world.close()
    assert status in (143, -15), (status, output)
    return found


def test_desktop_logout_with_a_seatless_login_left():
    """The desktop session ends and only seatless logins are left: the services are stopped once,
    with a line that says why, and start again at the next desktop login. The login that is left
    is not judged as a new display session."""
    cases = {
        'one ssh login': [_seatless(120, END, '31')],
        'several, one ending': [_seatless(90, END, '7'), _seatless(120, 151, '31'),
                                _seatless(133, END, '29')],
        'a remote desktop': [_seatless(90, END, 'c2')],
        'ssh ended, a program left': [_seatless(120, 150, '31'),
                                      _seatless(150, END, '31', state='closing')],
    }
    for name, seatless in cases.items():
        shown = [(90, 140, 'c4'), (140, 170, seatless[0][2]), (170, END, 'c9')]
        sessions = [_desktop(90, 140, 'c4'), *seatless, _desktop(170, END, 'c9')]
        said, changes, _, judged = _run(shown, sessions, end_at=182)
        assert said[0] == SEATLESS_LINE, (name, said)
        if 'program left' in name:
            # From then on nobody is logged in: the monitor waits for the next login
            assert "is left ('session 31 is closing')" in said.pop(1), (name, said)
            assert 'appeared after 20 s' in said.pop(1), (name, said)
        assert len(said) == 1, (name, said)
        assert changes == ([(140, change) for change in STOPS] +
                           [(170, change) for change in STARTS]), (name, changes)
        assert judged == ['c4', 'c9'], (name, judged)


def test_closing_desktop_session_does_not_count():
    """The desktop session stays 'closing' because a program of it lives on, and is still the
    seat's active one. It is no session at the machine any more."""
    said, changes, _, _ = _run(
        [(90, 140, 'c4'), (140, END, '31')],
        [_desktop(90, 140, 'c4'), (140, END, 'c4', 'seat0', 'closing', 'yes'),
         _seatless(90, END, '31')], end_at=160)
    assert said == [SEATLESS_LINE], said
    assert changes == [(140, change) for change in STOPS], changes


def test_desktop_session_shown_beside_seatless_logins():
    """The usual case with ssh logins before and after the desktop login: logind shows the
    desktop session, nothing is stopped, and the monitor asks 'loginctl' once for the session and
    once for its properties on each look."""
    said, changes, calls, judged = _run(
        [(90, END, 'c4')],
        [_seatless(90, END, '3'), _desktop(90, END, 'c4'), _seatless(111, 127, '31'),
         _seatless(118, END, '36')], end_at=150)
    assert said == [] and changes == [], (said, changes)
    assert judged == ['c4'], judged
    looks = [call.partition(' ')[2] for call in calls if call.startswith('128 ')]
    assert looks == ['show-user toshytester -p Display --value',
                     'show-session c4 -p State -p Active -p Seat'], looks


def test_seatless_login_shown_while_a_session_at_the_seat_runs():
    """An ssh login first, then a desktop started from a text console: logind goes on showing the
    ssh login. The keymapper stays while the session at the seat is active, is stopped when the
    user switches away from it, and starts again on the way back. The session at the seat is
    the one judged. The other console login of the user, not active, comes first in the list."""
    away = [(140, 156)]
    sessions = [_seatless(90, END, '3'), _desktop(90, END, '4', state='online'),
                _desktop(90, away[0][0], '5'), _desktop(*away[0], '5', state='online'),
                _desktop(away[0][1], END, '5'), _seatless(117, END, 'c2')]
    said, changes, _, judged = _run([(90, END, '3')], sessions, end_at=170)
    assert said == [INACTIVE_LINE], said
    assert _at(changes, 140) == STOPS and _at(changes, 156) == STARTS, changes
    assert len(changes) == len(STOPS) + len(STARTS), changes
    assert judged == ['5'], judged


def test_desktop_login_that_is_just_starting():
    """An ssh login is open and the config service came up before there was a desktop: it stays, for
    nobody has logged out at the machine. The desktop session is on the seat before logind shows it
    as the user's ('opening'); that alone is enough for its logout to count."""
    sessions = [_seatless(90, END, '3'), (131, 137, 'c6', 'seat0', 'opening', 'yes')]
    said, changes, _, judged = _run([(90, END, '3')], sessions, end_at=150)
    assert said == [SEATLESS_LINE], said
    assert changes == [(138, change) for change in STOPS], changes
    assert judged == ['3', 'c6'], judged


def test_ssh_login_only_starts_nothing():
    """Only an ssh login since the manager started, and a config service that is not up: nothing
    is started or stopped."""
    said, changes, _, _ = _run([(90, END, '3')], [_seatless(90, END, '3')], end_at=130,
                               config_state='inactive')
    assert said == [] and changes == [], (said, changes)


def test_desktop_without_a_seat_keeps_toshy():
    """No session at a seat since the monitor started (also one started anew after a logout, as by
    'toshy-services-restart'): Toshy goes on, whatever logins without a seat come and go. A session
    that was closing already when the monitor started is no login it has seen."""
    closing = (90, 133, 'c4', 'seat0', 'closing', 'no')
    sessions = [closing, _seatless(90, END, '31'), _seatless(90, 121, '7'), _seatless(110, END, 'c2')]
    said, changes, _, judged = _run([(90, 121, '7'), (121, END, '31')], sessions, end_at=170)
    assert said == [] and changes == [], (said, changes)
    assert judged == ['7', '31'], judged


def test_one_login_at_the_machine_beside_a_desktop_without_a_seat():
    """The user of such a desktop logs in at the machine and out again: Toshy is stopped, the log
    says how to go on, and a start of the config service that leaves the monitor alone is stopped
    too. The session at the machine counts when it was in the background all the time."""
    for state in ('active', 'online'):
        said, changes, _, _ = _run(
            [(90, END, '31')], [_seatless(90, END, '31'), _desktop(121, 141, 'c4', state=state)],
            end_at=175, config_events=[(157, 'active')])
        first = {'active': 142, 'online': 122}[state]
        reason = {'active': SEATLESS_LINE, 'online': INACTIVE_LINE}[state]
        assert said == [reason, SEATLESS_LINE], (state, said)
        assert changes == ([(first, change) for change in STOPS] +
                           [(158, change) for change in STOPS]), (state, changes)


def test_linger_over_several_logins():
    """With linger one monitor lives through it all: a login at the machine, a full logout, an ssh
    login (nothing is started for it at the login screen), a second login at the machine beside it,
    and its logout."""
    said, changes, _, judged = _run(
        [(90, 120, 'c4'), (140, 160, '31'), (160, 190, 'c9'), (190, END, '31')],
        [_desktop(90, 120, 'c4'), _seatless(140, END, '31'), _desktop(160, 190, 'c9')], end_at=205)
    assert said[-1] == SEATLESS_LINE and said.count(SEATLESS_LINE) == 1, said
    assert changes == ([(120, change) for change in STOPS] + [(160, change) for change in STARTS] +
                       [(190, change) for change in STOPS]), changes
    assert judged == ['c4', 'c9'], judged


def test_session_that_ends_while_it_is_asked_about():
    """The closing desktop session, or one of several ssh logins, is gone between the list of
    sessions and the question about it. That is no unreadable answer: the services stopped at the
    logout are not started again at the login screen, and are stopped when it happens at once."""
    sessions = [_desktop(90, 140, 'c4'), (140, END, 'c4', 'seat0', 'closing', 'no'),
                _seatless(90, END, '36'), _seatless(90, END, '31')]
    for leaving, when in (('c4', 146), ('c4', 140), ('36', 152)):
        said, changes, _, _ = _run([(90, 140, 'c4'), (140, END, '31')], sessions, end_at=164,
                                   broken=[(when, when + 2, f'leaving {leaving}')])
        assert said == [SEATLESS_LINE], (leaving, when, said)
        assert changes == [(140, change) for change in STOPS], (leaving, when, changes)


def test_what_cannot_be_read_stops_nothing():
    """The user's sessions cannot be read: the login shown counts as active, as logind says. When
    the answers come, they count."""
    sessions = [_desktop(90, 120, 'c4'), _seatless(90, END, '31'), _seatless(90, END, '36')]
    for broken in ('show-user', 'no-sessions', 'gone 36', 'bare 36', 'mute 36'):
        said, changes, _, _ = _run([(90, 120, 'c4'), (120, END, '31')], sessions, end_at=160,
                                   broken=[(90, 144, broken)])
        assert said == [SEATLESS_LINE], (broken, said)
        assert changes == [(144, change) for change in STOPS], (broken, changes)


# End of file #
