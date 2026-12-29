#!/usr/bin/env python3
"""
tests/test_sessmon_old_loginctl.py

How the session monitor ('scripts/tshysvc-sessmon') finds the user's login session: it asks
logind for the user's display session, never for "the" session without naming a user. An old
'loginctl' (systemd 239: RHEL 8 and its kind) answers 'session-status' without an ID for the
session named in XDG_SESSION_ID, or else the one the caller belongs to, and a user service
belongs to none. The same looks run on every version.

A session that is 'closing' is no login session. An answer that cannot be read is no logout.

The world is the one of 'test_sessmon_logout_linger.py' with a 'loginctl' of its own, whose
answers and error texts are those of systemd 239 on AlmaLinux 8.10. The test says which session
is the user's display session at which time ('display'), which sessions of the user there are,
with their seat, state and 'Active' ('sessions'), and when something is wrong ('broken').
"""
__version__ = '20261229'

import os
import sys

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.test_sessmon_logout_linger import (                  # noqa: E402
    _LogoutWorld, STARTS, STOPS)

END = 9000
INACTIVE_LINE = 'SESSMON_SVC: Stopping config service because session is inactive'
STOP_LINE = ("SESSMON_SVC: Stopping config service because it is 'active' while no login "
             "session of user 'toshytester' is shown")

LOGINCTL_STANDIN = '''#!/bin/sh
read -r now < "$WORLD/clock"
echo "$now $*" >> "$WORLD/loginctl.log"
during() { [ "$now" -ge "$1" ] && [ "$now" -lt "$2" ]; }
known() {
    while read -r from to sid seat state active; do
        during "$from" "$to" && [ "$sid" = "$1" ] && return 0
    done < "$WORLD/sessions"
    return 1
}
broken() {
    while read -r from to what; do
        during "$from" "$to" && [ "$what" = "$1" ] && return 0
    done < "$WORLD/broken"
    return 1
}
if broken no-bus; then
    echo "Failed to connect to bus: Connection refused" >&2
    exit 1
fi
case "$1" in
    session-status)
        if [ -z "$XDG_SESSION_ID" ]; then
            echo "Could not get properties: Caller does not belong to any known session" >&2
            exit 1
        fi
        if ! known "$XDG_SESSION_ID"; then
            echo "Failed to get session path: No session '$XDG_SESSION_ID' known" >&2
            exit 1
        fi
        echo "$XDG_SESSION_ID - toshytester (1000)"
        exit 0
        ;;
    list-sessions)
        echo "SESSION  UID USER        SEAT  TTY "
        while read -r from to sid seat state active; do
            during "$from" "$to" && echo "      $sid 1000 toshytester $seat tty2"
        done < "$WORLD/sessions"
        echo "     c1   42 gdm         seat0 tty1"
        echo "      9 1001 toshytester2 seat0 tty4"
        exit 0
        ;;
    show-user)
        [ "$2" = "toshytester" ] || exit 1
        if broken no-user; then
            echo "Failed to get user: User ID 1000 is not logged in or lingering" >&2
            exit 1
        fi
        broken odd-answer && echo "13 23" && exit 0
        case "$*" in
            *"-p Display --value")
                while read -r from to sid; do
                    during "$from" "$to" && echo "$sid" && exit 0
                done < "$WORLD/display"
                echo
                ;;
            *"-p Sessions --value")
                ids=''
                while read -r from to sid seat state active; do
                    during "$from" "$to" && ids="$ids$sid "
                done < "$WORLD/sessions"
                echo "${ids% }"
                ;;
        esac
        exit 0
        ;;
    show-session)
        if broken no-session-answer || ! known "$2"; then
            echo "Failed to get session path: No session '$2' known" >&2
            exit 1
        fi
        while read -r from to sid seat state active; do
            during "$from" "$to" && [ "$sid" = "$2" ] || continue
            [ "$seat" = "none" ] && seat=''
            case "$*" in *"-p State --value") echo "$state"; exit 0 ;; esac
            case "$*" in *"-p Seat"*) echo "Seat=$seat" ;; esac
            case "$*" in *"-p Active"*) echo "Active=$active" ;; esac
            case "$*" in *"-p State"*) echo "State=$state" ;; esac
            exit 0
        done < "$WORLD/sessions"
        ;;
esac
exit 1
'''


class _OldLoginctlWorld(_LogoutWorld):
    """The monitor's environment can hold an XDG_SESSION_ID, as the user manager's does."""
    stale_session = ''

    def env(self):
        environ = super().env()
        if self.stale_session:
            environ['XDG_SESSION_ID'] = self.stale_session
        return environ


def _run(display, sessions, end_at, stale_session='', broken=(), **world_options):
    """Returns (the monitor's lines, the changes, the sessions judged)."""
    world = _OldLoginctlWorld([], end_at=end_at, **world_options)
    world.stale_session = stale_session
    try:
        world.write(os.path.join('bin', 'loginctl'), LOGINCTL_STANDIN)
        for name, rows in (('display', display), ('sessions', sessions), ('broken', broken)):
            world.write(name, ''.join(' '.join(map(str, row)) + '\n' for row in rows))
        status, said, output = world.run()
        found = (said, world.changes(), world.lines_of('gamescope.log'))
    finally:
        world.close()
    assert status in (0, 143, -15), (status, output)     # 0: stopped during its wait
    return found


def test_session_after_a_boot_is_watched():
    """The display session is found at the first look. The services stop while another user has
    the screen (twice, for 14 s and for 6 s) and start again on the way back."""
    sessions = [(90, 120, '1', 'seat0', 'active', 'yes'), (120, 134, '1', 'seat0', 'online', 'no'),
                (134, 160, '1', 'seat0', 'active', 'yes'), (160, 166, '1', 'seat0', 'online', 'no'),
                (166, END, '1', 'seat0', 'active', 'yes'), (111, 127, '5', 'none', 'active', 'yes')]
    said, changes, judged = _run([(90, END, '1')], sessions, end_at=180)
    assert said == [INACTIVE_LINE, INACTIVE_LINE], said
    assert changes == [(when, change) for when, batch in (
        (120, STOPS), (134, STARTS), (160, STOPS), (166, STARTS)) for change in batch], changes
    assert judged == ['1'], judged


def test_logout_and_login_with_an_ended_session_in_the_environment():
    """With linger the monitor lives through a logout and a login. The session that its
    environment names is the one that ended, or one still 'closing'. The services stop once,
    start in the new session and stay up there."""
    ended = [(90, 140, '13', 'seat0', 'active', 'yes')]
    closing = ended + [(140, END, '13', 'seat0', 'closing', 'no')]
    new = [(170, END, '23', 'seat0', 'active', 'yes')]
    cases = {'ended': (ended, [(90, 140, '13')]),
             'closing': (closing, [(90, 140, '13')]),
             'closing and still the display session': (closing, [(90, 170, '13')])}
    for name, (old, display) in cases.items():
        said, changes, judged = _run(display + [(170, END, '23')], old + new, end_at=240,
                                     stale_session='13')
        assert said[0] == STOP_LINE and len(said) == 3, (name, said)
        reason = {'closing and still the display session': 'session 13 is closing'}.get(
            name, 'the user has no display session')
        assert f"is left ('{reason}')" in said[1], (name, said)
        assert 'appeared after 30 s' in said[2], (name, said)
        assert changes == ([(140, change) for change in STOPS] +
                           [(170, change) for change in STARTS]), (name, changes)
        assert judged == ['13', '23'], (name, judged)


def test_desktop_logout_with_an_ssh_login_left():
    """The ssh login becomes the display session at the logout: it has no seat, so the services
    stop."""
    said, changes, judged = _run(
        [(90, 140, '2'), (140, END, '31')],
        [(90, 140, '2', 'seat0', 'active', 'yes'), (118, END, '31', 'none', 'active', 'yes')],
        end_at=170)
    assert len(said) == 1 and 'only a login without a seat is left' in said[0], said
    assert changes == [(140, change) for change in STOPS], changes
    assert judged == ['2'], judged


def test_an_answer_that_cannot_be_read_is_no_logout():
    """The bus is away for a while, or the answer about the user or the session is no answer:
    the services stay up, with one line for each time, and the next logout counts as ever."""
    desktop = [(90, 170, '13', 'seat0', 'active', 'yes')]
    reasons = {'no-bus': 'Failed to connect to bus: Connection refused',
               'no-user': 'Failed to get user: User ID 1000 is not logged in or lingering',
               'odd-answer': 'unexpected answer: 13 23',
               'no-session-answer': 'no answer about session 13'}
    for what, reason in reasons.items():
        said, changes, _ = _run([(90, 170, '13')], desktop, end_at=180,
                                broken=[(110, 124, what), (140, 146, what)])
        line = (f"SESSMON_SVC: The login session of user 'toshytester' cannot be read ('{reason}'). "
                "Toshy is left as it is until logind answers; looking again every 2 s.")
        assert said[:3] == [line, line, STOP_LINE] and len(said) == 5, (what, said)
        assert changes == [(170, change) for change in STOPS], (what, changes)


def test_session_gone_before_logind_forgets_it():
    """At a logout, logind can name the display session a moment longer than it knows it: the stop
    comes with the next look, and the log has nothing about an answer that cannot be read."""
    said, changes, _ = _run([(90, 141, '13')], [(90, 139, '13', 'seat0', 'active', 'yes')], end_at=150)
    assert said[0] == STOP_LINE and not any('cannot be read' in line for line in said), said
    assert len(changes) == len(STOPS) and {when for when, _ in changes} <= {141, 142}, changes


def test_user_unknown_to_logind_is_logged_out():
    """'show-user' fails and logind's list of sessions does not name the user either."""
    said, changes, _ = _run([(90, 140, '13')], [(90, 140, '13', 'seat0', 'active', 'yes')],
                            end_at=150, broken=[(140, END, 'no-user')])
    assert said[0] == STOP_LINE and 'is not logged in or lingering' in said[1], said
    assert changes == [(140, change) for change in STOPS], changes


def test_unreadable_answer_after_a_logout():
    """After a logout, a config service that comes up while logind cannot be asked is left alone
    until it answers, and is stopped then."""
    said, changes, _ = _run([(90, 140, '13')], [(90, 140, '13', 'seat0', 'active', 'yes')],
                            end_at=175, broken=[(150, 160, 'no-bus')],
                            config_events=[(151, 'active')])
    assert changes == [(when, change) for when in (140, 160) for change in STOPS], (changes, said)


# End of file #
