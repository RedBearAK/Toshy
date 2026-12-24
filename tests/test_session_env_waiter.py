#!/usr/bin/env python3
"""
tests/test_session_env_waiter.py

The session environment gate's waiter ('scripts/tshysvc-session-env') run against a stand-in
'systemctl' with a timeline of the user manager's environment, a runtime folder of its own and
the waiter's test clock (no real time passes; see 'tests/session_env_standins.py'):

  - ready shapes: Wayland (type, display variable, its socket, a desktop name), X11, the
    Pop!_OS sequence ('tty' with the desktop name, then the socket, then the display
    variables, then 'wayland'), a socket that appears late;
  - soft-ready (status 3) only on a display that is up by its own socket of this user's, after
    the values stayed the same for 3 s (30 s for the default 'wayland-0' alone): a compositor
    from a text console, a session without a desktop name, an X server started from a console;
    never on a plain file, a link, a '.lock' name, a remote DISPLAY, or a stale 'wayland-0'
    when the real display variable arrives in time;
  - values in the $'...' form and hostile values count as not set and run nothing;
  - a wait of 25 simulated minutes: one line at the start, status lines at 30 s, 2 minutes,
    12 and 22 minutes, one ready line, and no exit before;
  - a user manager that does not answer; '--check'.
"""
__version__ = '20261223'

import os
import re
import sys

sys.dont_write_bytecode = True

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(TESTS_DIR))

from tests.session_env_standins import GateWorld, step

READY_RGX = re.compile(r'^Toshy session env: ready after (\d+\.\d) s: ')
SOFT_RGX = re.compile(r'^Toshy session env: soft-ready after (\d+\.\d) s, on ')
STILL_RGX = re.compile(r'^Toshy session env: still waiting after (\d+) s; missing: ')
WAITING_PREFIX = "Toshy session env: waiting for the desktop session's environment"

KDE_ENV = ['XDG_SESSION_TYPE=wayland', 'WAYLAND_DISPLAY=wayland-0', 'XDG_CURRENT_DESKTOP=KDE',
           'XDG_SESSION_DESKTOP=KDE', 'DISPLAY=:0', 'KDE_SESSION_VERSION=6']


def _ready_secs(lines):
    found = [READY_RGX.match(line) for line in lines]
    found = [match for match in found if match]
    return float(found[0].group(1)) if len(found) == 1 else None


def _soft_secs(lines):
    found = [SOFT_RGX.match(line) for line in lines]
    found = [match for match in found if match]
    return float(found[0].group(1)) if len(found) == 1 else None


def test_ready_shapes():
    """Wayland and X11 sessions that are complete at the first look: ready at once, status 0;
    the desktop name may come from any of the three variables."""
    cases = [
        ('KDE on Wayland', [step(0, KDE_ENV, sockets=['run:wayland-0'])], "desktop 'KDE'"),
        ('Xfce on X11, name only in DESKTOP_SESSION',
            [step(0, ['XDG_SESSION_TYPE=x11', 'DISPLAY=:0.0', 'DESKTOP_SESSION=xfce'])],
            '(from DESKTOP_SESSION)'),
        ('GNOME, an absolute WAYLAND_DISPLAY',
            [step(0, ['XDG_SESSION_TYPE=wayland', 'WAYLAND_DISPLAY=@RUNTIME@/wl-gnome-3',
                      'XDG_CURRENT_DESKTOP=ubuntu:GNOME'], sockets=['run:wl-gnome-3'])],
            "desktop 'ubuntu:GNOME'"),
    ]
    for label, steps, expected_text in cases:
        with GateWorld(steps) as world:
            status, lines, _ = world.run_waiter()
        assert status == 0, (label, status, lines)
        assert _ready_secs(lines) == 0.0, (label, lines)
        assert expected_text in lines[-1], (label, lines)
        assert not any(line.startswith(WAITING_PREFIX) for line in lines), (label, lines)


def test_pop_sequence():
    """Pop!_OS: 'tty' with COSMIC, the socket at 1.5 s, the display variables at 4 s (still
    'tty'), 'wayland' at 5.25 s: ready at 5.25 s with status 0, never soft-ready."""
    tty_env = ['XDG_SESSION_TYPE=tty', 'XDG_CURRENT_DESKTOP=COSMIC']
    display_env = tty_env + ['WAYLAND_DISPLAY=wayland-1', 'DISPLAY=:1']
    steps = [step(0, tty_env), step(1.5, tty_env, sockets=['run:wayland-1']),
             step(4, display_env, sockets=['run:wayland-1']),
             step(5.25, ['XDG_SESSION_TYPE=wayland'] + display_env[1:], sockets=['run:wayland-1'])]
    with GateWorld(steps) as world:
        status, lines, _ = world.run_waiter()
    assert status == 0, (status, lines)
    assert _ready_secs(lines) == 5.2, lines
    assert _soft_secs(lines) is None, lines
    assert sum(line.startswith(WAITING_PREFIX) for line in lines) == 1, lines
    assert "XDG_SESSION_TYPE 'wayland' or 'x11' (now 'tty')" in lines[1], lines


def test_pop_tty_phase_waits_for_its_display_variable():
    """'tty' with COSMIC and the compositor's socket already there, but no display variable for
    20 s: it keeps waiting (a socket that no variable names is no evidence there), and is
    ready once WAYLAND_DISPLAY and then 'wayland' arrive."""
    tty_env = ['XDG_SESSION_TYPE=tty', 'XDG_CURRENT_DESKTOP=COSMIC']
    steps = [step(0, tty_env), step(0.5, tty_env, sockets=['run:wayland-1']),
             step(20, tty_env + ['WAYLAND_DISPLAY=wayland-1'], sockets=['run:wayland-1']),
             step(21, ['XDG_SESSION_TYPE=wayland', 'XDG_CURRENT_DESKTOP=COSMIC',
                       'WAYLAND_DISPLAY=wayland-1'], sockets=['run:wayland-1'])]
    with GateWorld(steps) as world:
        status, lines, _ = world.run_waiter()
    assert status == 0, (status, lines)
    assert _ready_secs(lines) == 21.0, lines
    assert _soft_secs(lines) is None, lines


def test_socket_appears_late():
    """GNOME with every variable at once, the socket only after 7 s: waiting names the socket,
    ready at 7 s."""
    env = ['XDG_SESSION_TYPE=wayland', 'WAYLAND_DISPLAY=wayland-2', 'XDG_CURRENT_DESKTOP=GNOME',
           'DESKTOP_SESSION=gnome']
    with GateWorld([step(0, env), step(7, env, sockets=['run:wayland-2'])]) as world:
        status, lines, _ = world.run_waiter()
        socket_path = world.path('runtime', 'wayland-2')
    assert status == 0, (status, lines)
    assert _ready_secs(lines) == 7.0, lines
    assert f"the Wayland socket '{socket_path}'" in lines[1], lines


def test_soft_ready_shapes():
    """A display up by its own socket, without the type or the desktop name saying so: soft-ready
    (status 3) once nothing changed for 3 s, the line naming the evidence."""
    cases = [
        ('sway from a console: tty, its socket, a desktop name',
            [step(0, ['XDG_SESSION_TYPE=tty', 'WAYLAND_DISPLAY=wayland-1',
                      'XDG_CURRENT_DESKTOP=sway'], sockets=['run:wayland-1'])],
            3.0, "the Wayland socket"),
        ('river without a desktop name',
            [step(0, ['XDG_SESSION_TYPE=wayland', 'WAYLAND_DISPLAY=wayland-3'],
                  sockets=['run:wayland-3'])],
            3.0, "the Wayland socket"),
        ('startx: no type, a local DISPLAY with its own X socket',
            [step(0, ['DISPLAY=:3']), step(1.25, ['DISPLAY=:3'], sockets=['x11:X3'])],
            4.2, "the X socket"),
        ('X11 without a desktop name',
            [step(0, ['XDG_SESSION_TYPE=x11', 'DISPLAY=:0'])],
            3.0, "session type 'x11' with DISPLAY ':0'"),
        ('only the default socket, WAYLAND_DISPLAY never arrives',
            [step(0, ['XDG_SESSION_TYPE=wayland', 'XDG_CURRENT_DESKTOP=LXQt'],
                  sockets=['run:wayland-0'])],
            30.0, "the default Wayland socket"),
    ]
    for label, steps, expected_secs, evidence in cases:
        with GateWorld(steps) as world:
            status, lines, _ = world.run_waiter()
        assert status == 3, (label, status, lines)
        assert _soft_secs(lines) == expected_secs, (label, lines)
        assert evidence in lines[-1] and 'still missing:' in lines[-1], (label, lines)
        assert _ready_secs(lines) is None, (label, lines)


def test_stale_default_socket_beside_the_live_one():
    """KDE with a stale 'wayland-0' and the live 'wayland-1' in the runtime folder, and
    WAYLAND_DISPLAY arriving 8 s after the type: a full ready on 'wayland-1', not a soft-ready
    on the stale socket."""
    base = ['XDG_SESSION_TYPE=wayland', 'XDG_CURRENT_DESKTOP=KDE', 'XDG_SESSION_DESKTOP=KDE']
    sockets = ['run:wayland-0', 'run:wayland-1']
    steps = [step(0, base, sockets=sockets),
             step(8, base + ['WAYLAND_DISPLAY=wayland-1', 'DISPLAY=:1'], sockets=sockets)]
    with GateWorld(steps) as world:
        status, lines, _ = world.run_waiter()
    assert status == 0, (status, lines)
    assert _ready_secs(lines) == 8.0, lines
    assert "WAYLAND_DISPLAY 'wayland-1' (socket present)" in lines[-1], lines
    assert _soft_secs(lines) is None, lines


def test_no_evidence_from_what_is_not_an_own_socket():
    """A plain file, a link to a socket, a '.lock' name, a name with a slash and a remote
    DISPLAY are no evidence: still waiting after 3 s, until a real socket comes at 12 s."""
    sway = ['XDG_SESSION_TYPE=tty', 'XDG_CURRENT_DESKTOP=sway']
    final = step(12, sway + ['WAYLAND_DISPLAY=wayland-1'], sockets=['run:wayland-1'])
    cases = [
        ('plain file', [step(0, sway + ['WAYLAND_DISPLAY=wayland-1'], plain=['run:wayland-1'])]),
        ('link to a socket', [step(0, sway + ['WAYLAND_DISPLAY=wayland-1'],
                                   sockets=['run:real-socket'],
                                   links=[('run:wayland-1', 'real-socket')])]),
        ('lock name', [step(0, sway + ['WAYLAND_DISPLAY=wayland-4.lock'],
                            sockets=['run:wayland-4.lock'])]),
        ('name with a slash', [step(0, sway + ['WAYLAND_DISPLAY=sub/wayland-1'])]),
        ('ssh X forwarding', [step(0, ['XDG_SESSION_TYPE=tty', 'DISPLAY=localhost:10.0'],
                                   sockets=['x11:X10'])]),
    ]
    for label, steps in cases:
        with GateWorld(steps + [final]) as world:
            status, lines, _ = world.run_waiter()
        assert status == 3, (label, status, lines)
        assert _soft_secs(lines) == 15.0, (label, lines)


def test_quoted_and_hostile_values():
    """Values in the $'...' form, with shell syntax, spaces or over 200 characters count as not
    set: nothing they contain runs, and the lines name the variables not accepted."""
    for label, bad_lines in [
            ('dollar-quote form', ["XDG_CURRENT_DESKTOP=$'KDE\\n'"]),
            ('command substitution', ['XDG_CURRENT_DESKTOP=$(touch @RUNTIME@/ran)']),
            ('backticks and semicolon', ['XDG_CURRENT_DESKTOP=KDE;`touch @RUNTIME@/ran`']),
            ('a space', ['XDG_CURRENT_DESKTOP=KDE Plasma']),
            ('very long', ['XDG_CURRENT_DESKTOP=' + 'K' * 260]),
            ]:
        with GateWorld([step(0, ['XDG_SESSION_TYPE=wayland', 'WAYLAND_DISPLAY=wayland-0',
                                 'line without an equals sign'] + bad_lines,
                                sockets=['run:wayland-0'])]) as world:
            status, lines, _ = world.run_waiter()
            trap_made = os.path.lexists(world.path('runtime', 'ran'))
        assert not trap_made, label
        assert status == 3, (label, status, lines)
        assert 'values not accepted: XDG_CURRENT_DESKTOP' in lines[-1], (label, lines)


def test_long_wait_line_schedule():
    """A text console for 25 minutes, then KDE: one line at the start, status lines at 30 s,
    2 minutes, 12 and 22 minutes, then ready at exactly 1500 s; nothing exits before."""
    with GateWorld([step(0, ['XDG_SESSION_TYPE=tty']),
                    step(1500, KDE_ENV, sockets=['run:wayland-0'])]) as world:
        status, lines, _ = world.run_waiter(timeout=300)
        polls = sum(1 for call in world.calls() if call == ['show-environment'])
    assert status == 0, (status, lines)
    assert sum(line.startswith(WAITING_PREFIX) for line in lines) == 1, lines
    still = [int(match.group(1)) for match in (STILL_RGX.match(line) for line in lines) if match]
    assert still == [30, 120, 720, 1320], lines
    assert _ready_secs(lines) == 1500.0, lines
    assert all('systemctl --user import-environment' in line for line in lines
               if line.startswith(WAITING_PREFIX) or STILL_RGX.match(line)), lines
    # 0.25 s steps to 10 s, 1 s steps to 60 s, then 5 s steps: 40 + 50 + 288 polls, and one
    # more at 1500 s.
    assert polls == 40 + 50 + 288 + 1, polls


def test_user_manager_not_answering():
    """'systemctl --user show-environment' fails for 6 s: waiting names the missing answer,
    then ready."""
    with GateWorld([step(0, [], fail=True), step(6, KDE_ENV, sockets=['run:wayland-0'])]) as world:
        status, lines, _ = world.run_waiter()
    assert status == 0, (status, lines)
    assert "an answer from 'systemctl --user show-environment'" in lines[1], lines
    assert _ready_secs(lines) == 6.0, lines


def test_check_mode():
    """'--check' takes one look: 0 and 'ready' for a full session, 0 and 'ready once nothing
    changes' for a soft one, 1 and 'waiting for' otherwise; it never waits."""
    cases = [
        ([step(0, KDE_ENV, sockets=['run:wayland-0'])], 0, 'ready: '),
        ([step(0, ['XDG_SESSION_TYPE=wayland', 'WAYLAND_DISPLAY=wayland-5'],
               sockets=['run:wayland-5'])], 0, 'ready once nothing changes'),
        ([step(0, ['XDG_SESSION_TYPE=tty'])], 1, 'waiting for: '),
        ([step(0, [], fail=True)], 1, "waiting for: an answer from"),
    ]
    for steps, expected_status, prefix in cases:
        with GateWorld(steps) as world:
            status, lines, _ = world.run_waiter(args=('--check',), timeout=30)
            polls = len(world.calls())
        assert status == expected_status and len(lines) == 1, (status, lines)
        assert lines[0].startswith(prefix), lines
        assert polls == 1, polls
    with GateWorld([step(0, [])]) as world:
        status, lines, stderr = world.run_waiter(args=('--wait-forever',), timeout=30)
    assert status == 2 and "unknown argument '--wait-forever'" in stderr, (status, stderr)

# End of file #
