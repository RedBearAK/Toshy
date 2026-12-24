#!/usr/bin/env python3
"""
tests/test_session_env_waiter.py

The session environment gate's waiter ('scripts/tshysvc-session-env') run against a stand-in
'systemctl' with a timeline of the user manager's environment, a runtime folder of its own and
the waiter's test clock (no real time passes; see 'tests/session_env_standins.py'):

  - ready shapes: Wayland (type, display variable, its socket, a desktop name), X11, the
    Pop!_OS sequence ('tty' with the desktop name, then the socket, then the display
    variables, then 'wayland'), a socket that appears late;
  - soft-ready (status 3 after 3 s unchanged): a display up by its socket, for any type value
    (empty, 'tty', 'unspecified', 'mir'), an X socket of this user's or root's, type 'x11'
    with DISPLAY and no desktop name;
  - weak-ready (status 3 after 30 s unchanged): a type and a display variable whose socket is
    not confirmed (missing, someone else's, a plain file, a link, remote, refused), or a type
    and an own display socket with no display variable;
  - waiting without limit: nothing imported, a type with no display variable and no own display
    socket, no type and no display that is up; values that keep changing;
  - a refused WAYLAND_DISPLAY is not "unset"; values in the $'...' form and hostile values run
    nothing;
  - a wait of 25 simulated minutes: one line at the start, status lines at 30 s, 2 minutes,
    12 and 22 minutes, one ready line, and no exit before;
  - a user manager that does not answer; '--check', '--before-start', the two judge modes;
    refused arguments; the test clock honoured only with the test-only word.
"""
__version__ = '20261223'

import os
import re
import sys
import stat
import json
import subprocess

sys.dont_write_bytecode = True

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(TESTS_DIR))

from tests.session_env_standins import GateWorld, step, WAITER_PATH

READY_RGX = re.compile(r'^Toshy session env: ready after (\d+\.\d) s: ')
SOFT_RGX = re.compile(r'^Toshy session env: soft-ready after (\d+\.\d) s, on ')
WEAK_RGX = re.compile(r'^Toshy session env: weak-ready after (\d+\.\d) s, on ')
STILL_RGX = re.compile(r'^Toshy session env: still waiting after (\d+) s; missing: ')
WAITING_PREFIX = "Toshy session env: waiting for the desktop session's environment"

KDE_ENV = ['XDG_SESSION_TYPE=wayland', 'WAYLAND_DISPLAY=wayland-0', 'XDG_CURRENT_DESKTOP=KDE',
           'XDG_SESSION_DESKTOP=KDE', 'DISPLAY=:0', 'KDE_SESSION_VERSION=6']

# A socket of root's that exists on a systemd host with a system bus: an absolute
# WAYLAND_DISPLAY that names it is a socket, but not this user's. Only looked at (lstat).
ROOT_SOCKET_PATH = '/run/dbus/system_bus_socket'


def _found_secs(rgx, lines):
    found = [rgx.match(line) for line in lines]
    found = [match for match in found if match]
    return float(found[0].group(1)) if len(found) == 1 else None


def _ready_secs(lines):
    return _found_secs(READY_RGX, lines)


def _soft_secs(lines):
    return _found_secs(SOFT_RGX, lines)


def _weak_secs(lines):
    return _found_secs(WEAK_RGX, lines)


def _root_socket_there():
    try:
        socket_stat = os.lstat(ROOT_SOCKET_PATH)
    except OSError:
        return False
    return stat.S_ISSOCK(socket_stat.st_mode) and socket_stat.st_uid == 0


def _stat_owner_standin(world, owners):
    """A 'stat' first on the world's PATH: for 'stat -c %u -- <path>' of a path named in
    'owners' (folder key and name, 'x11:X5') it prints that owner; anything else goes to the
    real 'stat'."""
    table = {}
    for name, owner in owners.items():
        folder_key, _, base = name.partition(':')
        folder = world.path('runtime' if folder_key == 'run' else 'x11')
        table[os.path.join(folder, base)] = owner
    with open(world.path('stat-owners.json'), 'w', encoding='utf-8') as table_file:
        json.dump(table, table_file)
    standin_path = world.path('bin', 'stat')
    with open(standin_path, 'w', encoding='utf-8') as standin_file:
        standin_file.write(
            f'#!{sys.executable} -IS\n'
            'import os, sys, json\n'
            f'table = json.load(open({world.path("stat-owners.json")!r}))\n'
            'args = sys.argv[1:]\n'
            "if args[:3] == ['-c', '%u', '--'] and len(args) == 4 and args[3] in table:\n"
            '    print(table[args[3]]); sys.exit(0)\n'
            "os.execv('/usr/bin/stat', ['stat'] + args)\n")
    os.chmod(standin_path, 0o755)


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
    assert _soft_secs(lines) is None and _weak_secs(lines) is None, lines
    assert sum(line.startswith(WAITING_PREFIX) for line in lines) == 1, lines
    assert "XDG_SESSION_TYPE 'wayland' or 'x11' (now 'tty')" in lines[1], lines


def test_pop_tty_phase_with_its_socket_waits_for_its_display_variable():
    """'tty' with COSMIC and the compositor's socket already there, but no display variable for
    20 s: a socket that no variable names is weak evidence (30 s), so it is still waiting at
    20 s and ready once WAYLAND_DISPLAY and then 'wayland' arrive."""
    tty_env = ['XDG_SESSION_TYPE=tty', 'XDG_CURRENT_DESKTOP=COSMIC']
    steps = [step(0, tty_env), step(0.5, tty_env, sockets=['run:wayland-1']),
             step(20, tty_env + ['WAYLAND_DISPLAY=wayland-1'], sockets=['run:wayland-1']),
             step(21, ['XDG_SESSION_TYPE=wayland', 'XDG_CURRENT_DESKTOP=COSMIC',
                       'WAYLAND_DISPLAY=wayland-1'], sockets=['run:wayland-1'])]
    with GateWorld(steps) as world:
        status, lines, _ = world.run_waiter()
    assert status == 0, (status, lines)
    assert _ready_secs(lines) == 21.0, lines
    assert _soft_secs(lines) is None and _weak_secs(lines) is None, lines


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
    assert f"the Wayland socket '{socket_path}' of this user's" in lines[1], lines


def test_soft_ready_shapes():
    """A display up by its socket, the full rule not met, for any type value: soft-ready
    (status 3) once nothing changed for 3 s, the line naming the evidence. An X socket counts
    when it is this user's or root's ('stat' stand-in for the owner)."""
    cases = [
        ('sway from a console: tty, its socket, a desktop name',
            [step(0, ['XDG_SESSION_TYPE=tty', 'WAYLAND_DISPLAY=wayland-1',
                      'XDG_CURRENT_DESKTOP=sway'], sockets=['run:wayland-1'])],
            {}, 3.0, "the Wayland socket"),
        ('river without a desktop name',
            [step(0, ['XDG_SESSION_TYPE=wayland', 'WAYLAND_DISPLAY=wayland-3'],
                  sockets=['run:wayland-3'])],
            {}, 3.0, "the Wayland socket"),
        ('labwc with no type at all',
            [step(0, ['WAYLAND_DISPLAY=wayland-2', 'XDG_CURRENT_DESKTOP=labwc:wlroots'],
                  sockets=['run:wayland-2'])],
            {}, 3.0, "the Wayland socket"),
        ("type 'mir' with its socket",
            [step(0, ['XDG_SESSION_TYPE=mir', 'WAYLAND_DISPLAY=wayland-4',
                      'XDG_CURRENT_DESKTOP=Lomiri'], sockets=['run:wayland-4'])],
            {}, 3.0, "the Wayland socket"),
        ('startx: no type, a local DISPLAY with its own X socket',
            [step(0, ['DISPLAY=:3']), step(1.25, ['DISPLAY=:3'], sockets=['x11:X3'])],
            {}, 4.2, "the X socket"),
        ("startx with a root X server: type 'tty', the X socket root's",
            [step(0, ['XDG_SESSION_TYPE=tty', 'DISPLAY=:0', 'XDG_CURRENT_DESKTOP=i3'],
                  sockets=['x11:X0'])],
            {'x11:X0': 0}, 3.0, "the X socket"),
        ("type 'unspecified' with DISPLAY and its X socket",
            [step(0, ['XDG_SESSION_TYPE=unspecified', 'DISPLAY=:2.0',
                      'XDG_CURRENT_DESKTOP=XFCE'], sockets=['x11:X2'])],
            {}, 3.0, "the X socket"),
        ('X11 without a desktop name',
            [step(0, ['XDG_SESSION_TYPE=x11', 'DISPLAY=:0'])],
            {}, 3.0, "session type 'x11' with DISPLAY ':0'"),
    ]
    for label, steps, owners, expected_secs, evidence in cases:
        with GateWorld(steps) as world:
            if owners:
                _stat_owner_standin(world, owners)
            status, lines, _ = world.run_waiter()
        assert status == 3, (label, status, lines)
        assert _soft_secs(lines) == expected_secs, (label, lines)
        assert evidence in lines[-1] and 'still missing:' in lines[-1], (label, lines)
        assert _ready_secs(lines) is None and _weak_secs(lines) is None, (label, lines)


def test_weak_ready_shapes():
    """A type and lesser display evidence: weak-ready (status 3) once nothing changed for 30 s,
    never sooner."""
    cases = [
        ('only the default socket, WAYLAND_DISPLAY never arrives',
            [step(0, ['XDG_SESSION_TYPE=wayland', 'XDG_CURRENT_DESKTOP=LXQt'],
                  sockets=['run:wayland-0'])],
            {}, 30.0, "the Wayland socket"),
        ("type 'wayland', no WAYLAND_DISPLAY, only 'wayland-1' there",
            [step(0, ['XDG_SESSION_TYPE=wayland', 'XDG_CURRENT_DESKTOP=KDE'],
                  sockets=['run:wayland-1'])],
            {}, 30.0, "with WAYLAND_DISPLAY unset"),
        ("type 'unspecified', DISPLAY with no X socket",
            [step(0, ['XDG_SESSION_TYPE=unspecified', 'DISPLAY=:0',
                      'XDG_CURRENT_DESKTOP=XFCE'])],
            {}, 30.0, "whose X socket is not confirmed"),
        ("type 'tty', DISPLAY whose X socket is someone else's",
            [step(0, ['XDG_SESSION_TYPE=tty', 'DISPLAY=:5', 'XDG_CURRENT_DESKTOP=i3'],
                  sockets=['x11:X5'])],
            {'x11:X5': os.getuid() + 4242}, 30.0, "whose X socket is not confirmed"),
        ("type 'tty', a remote DISPLAY",
            [step(0, ['XDG_SESSION_TYPE=tty', 'DISPLAY=localhost:10.0'])],
            {}, 30.0, "whose X socket is not confirmed"),
        ("type 'x11', no DISPLAY, an X socket of this user's",
            [step(0, ['XDG_SESSION_TYPE=x11', 'DESKTOP_SESSION=openbox'], sockets=['x11:X4'])],
            {}, 30.0, "DISPLAY unset"),
        ("type 'wayland', WAYLAND_DISPLAY naming a plain file",
            [step(0, ['XDG_SESSION_TYPE=wayland', 'WAYLAND_DISPLAY=wayland-1',
                      'XDG_CURRENT_DESKTOP=GNOME'], plain=['run:wayland-1'])],
            {}, 30.0, "whose socket is not confirmed"),
    ]
    for label, steps, owners, expected_secs, evidence in cases:
        with GateWorld(steps) as world:
            if owners:
                _stat_owner_standin(world, owners)
            status, lines, _ = world.run_waiter()
        assert status == 3, (label, status, lines)
        assert _weak_secs(lines) == expected_secs, (label, lines)
        assert evidence in lines[-1], (label, lines)
        assert _soft_secs(lines) is None and _ready_secs(lines) is None, (label, lines)


def test_foreign_wayland_socket_is_weak_not_soft():
    """An absolute WAYLAND_DISPLAY naming root's system bus socket (a socket, not this user's),
    with type and desktop: not ready and not soft (the ownership check), weak by its 30 s."""
    if not _root_socket_there():
        return
    env = ['XDG_SESSION_TYPE=wayland', f'WAYLAND_DISPLAY={ROOT_SOCKET_PATH}',
           'XDG_CURRENT_DESKTOP=KDE']
    with GateWorld([step(0, env)]) as world:
        status, lines, _ = world.run_waiter()
    assert status == 3 and _weak_secs(lines) == 30.0, (status, lines)
    assert f"socket '{ROOT_SOCKET_PATH}' is not this user's" in lines[-1], lines


def test_keeps_waiting_shapes():
    """Nothing imported; a type with no display variable and no own display socket (ssh, a
    lingering manager, a console login, Pop!_OS's 'tty' phase before its compositor); no type
    with a DISPLAY whose X socket is missing; no type with only an own Wayland socket: no exit
    for 200 s, then ready when KDE arrives."""
    cases = [
        ('nothing imported', step(0, [])),
        ('ssh login', step(0, ['XDG_SESSION_TYPE=tty'])),
        ("Pop!_OS 'tty' phase", step(0, ['XDG_SESSION_TYPE=tty', 'XDG_CURRENT_DESKTOP=COSMIC'])),
        ("type 'wayland' and a desktop, no display", step(0, ['XDG_SESSION_TYPE=wayland',
                                                              'XDG_CURRENT_DESKTOP=GNOME'])),
        ('no type, DISPLAY without its X socket', step(0, ['DISPLAY=:7',
                                                           'XDG_CURRENT_DESKTOP=i3'])),
        ('no type, a stale own Wayland socket', step(0, ['XDG_CURRENT_DESKTOP=sway'],
                                                     sockets=['run:wayland-0'])),
    ]
    for label, first in cases:
        with GateWorld([first, step(200, KDE_ENV, sockets=['run:wayland-0'])]) as world:
            status, lines, _ = world.run_waiter()
        assert status == 0 and _ready_secs(lines) == 200.0, (label, status, lines)
        assert _soft_secs(lines) is None and _weak_secs(lines) is None, (label, lines)


def test_values_that_keep_changing_hold_the_gate():
    """A weak shape whose DISPLAY changes every 20 s, five times: weak-ready only 30 s after the
    last change (at 110 s), never between."""
    steps = [step(seconds, ['XDG_SESSION_TYPE=tty', f'DISPLAY=:{number}'])
             for seconds, number in ((0, 5), (20, 6), (40, 9), (60, 6), (80, 11))]
    with GateWorld(steps) as world:
        status, lines, _ = world.run_waiter()
    assert status == 3 and _weak_secs(lines) == 110.0, (status, lines)


def test_refused_wayland_display_is_not_unset():
    """WAYLAND_DISPLAY in the $'...' form beside an own 'wayland-0': the line says the value was
    refused, and the default socket is not taken as evidence in its place. Without a type it
    keeps waiting (a refused value and an own socket are no display that is up)."""
    refused = "WAYLAND_DISPLAY=$'wayland-0\\n'"
    with GateWorld([step(0, ['XDG_SESSION_TYPE=wayland', refused, 'XDG_CURRENT_DESKTOP=KDE'],
                         sockets=['run:wayland-0'])]) as world:
        status, lines, _ = world.run_waiter()
    assert status == 3 and _weak_secs(lines) == 30.0, (status, lines)
    assert 'a WAYLAND_DISPLAY value this reader refused' in lines[-1], lines
    assert 'with WAYLAND_DISPLAY unset' not in lines[-1], lines
    assert 'values not accepted: WAYLAND_DISPLAY' in lines[-1], lines
    with GateWorld([step(0, [refused, 'XDG_CURRENT_DESKTOP=sway'], sockets=['run:wayland-0']),
                    step(120, KDE_ENV, sockets=['run:wayland-0'])]) as world:
        status, lines, _ = world.run_waiter()
    assert status == 0 and _ready_secs(lines) == 120.0, (status, lines)


def test_stale_default_socket_beside_the_live_one():
    """KDE with a stale 'wayland-0' and the live 'wayland-1' in the runtime folder, and
    WAYLAND_DISPLAY arriving 8 s after the type: a full ready on 'wayland-1', not a weak-ready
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
    assert _soft_secs(lines) is None and _weak_secs(lines) is None, lines


def test_no_soft_evidence_from_what_is_not_an_own_socket():
    """A plain file, a link to a socket, a '.lock' name, a name with a slash and a remote
    DISPLAY are no soft evidence: still waiting after 3 s (they are weak, 30 s), until a real
    socket comes at 12 s and the soft-ready follows 3 s later."""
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
        ('link to an X socket', [step(0, ['XDG_SESSION_TYPE=tty', 'DISPLAY=:6'],
                                      sockets=['x11:X60'], links=[('x11:X6', 'X60')])]),
    ]
    for label, steps in cases:
        with GateWorld(steps + [final]) as world:
            status, lines, _ = world.run_waiter()
        assert status == 3, (label, status, lines)
        assert _soft_secs(lines) == 15.0, (label, lines)


def test_quoted_and_hostile_values():
    """Values in the $'...' form, with shell syntax, spaces or over 200 characters count as not
    accepted: nothing they contain runs, and the lines name the variables not accepted."""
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


def test_check_and_before_start_modes():
    """'--check' and '--before-start' take one look: 0 for a full session ('--before-start'
    prints nothing then), 3 for a soft or weak one, 1 when the gate would wait; one line
    otherwise, and never a wait."""
    cases = [
        ('full', [step(0, KDE_ENV, sockets=['run:wayland-0'])], 0, 'ready: ', None),
        ('soft', [step(0, ['XDG_SESSION_TYPE=wayland', 'WAYLAND_DISPLAY=wayland-5'],
                       sockets=['run:wayland-5'])], 3,
            'settling: soft-ready once nothing changes for 3 s',
            'stay unchanged for 3 s'),
        ('weak', [step(0, ['XDG_SESSION_TYPE=tty', 'DISPLAY=:9'])], 3,
            'settling: weak-ready once nothing changes for 30 s', 'stay unchanged for 30 s'),
        ('waiting', [step(0, ['XDG_SESSION_TYPE=tty'])], 1, 'waiting for: ',
            'start by themselves when it arrives'),
        ('no answer', [step(0, [], fail=True)], 1, "waiting for: an answer from",
            "is waiting for: an answer from"),
    ]
    for label, steps, expected_status, check_prefix, start_text in cases:
        with GateWorld(steps) as world:
            status, lines, _ = world.run_waiter(args=('--check',), timeout=30)
            start_status, start_lines, _ = world.run_waiter(args=('--before-start',), timeout=30)
            polls = len(world.calls())
        assert status == expected_status and len(lines) == 1, (label, status, lines)
        assert lines[0].startswith(check_prefix), (label, lines)
        assert start_status == expected_status, (label, start_status, start_lines)
        if start_text is None:
            assert start_lines == [], (label, start_lines)
        else:
            assert len(start_lines) == 1 and start_text in start_lines[0], (label, start_lines)
            assert 'toshy-services-status' in start_lines[0], (label, start_lines)
        assert polls == 2, (label, polls)


def _judge(world, args, extra_env=None):
    env = world.env(clock=False)
    env.update(extra_env or {})
    proc = subprocess.run(['bash', WAITER_PATH, *args], env=env, capture_output=True,
                          text=True, timeout=30, stdin=subprocess.DEVNULL)
    return proc.returncode, proc.stdout.splitlines(), proc.stderr


def test_judge_modes():
    """'--judge-self' and '--judge-file' judge an environment by the gate's rule (no systemctl
    call): 0 complete, 3 a display in evidence, 1 incomplete, 2 for an unreadable file. In a
    file a later entry replaces an earlier one, a refused value counts as refused, and the
    last entry needs no closing NUL."""
    with GateWorld([step(0, [])]) as world:
        socket_made = world.path('runtime', 'wayland-1')
        import socket as socket_module
        sock = socket_module.socket(socket_module.AF_UNIX)
        sock.bind(socket_made)
        sock.close()
        full = {'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-1',
                'XDG_CURRENT_DESKTOP': 'KDE'}
        self_cases = [
            ('complete', full, 0, 'complete: '),
            ('no desktop name', dict(full, XDG_CURRENT_DESKTOP=''), 3, 'soft: '),
            ("type 'tty' while the manager says 'wayland'", dict(full, XDG_SESSION_TYPE='tty'),
                3, 'soft: '),
            ('socket missing', dict(full, WAYLAND_DISPLAY='wayland-8'), 3, 'weak: '),
            ('nothing', {}, 1, 'incomplete; '),
        ]
        for label, session_env, expected, text in self_cases:
            status, lines, _ = _judge(world, ['--judge-self'], session_env)
            assert status == expected and len(lines) == 1 and text in lines[0], \
                (label, status, lines)
        file_cases = [
            ('complete, closing NUL', b'XDG_SESSION_TYPE=wayland\0WAYLAND_DISPLAY=wayland-1\0'
                b'PATH=/usr/bin\0XDG_SESSION_DESKTOP=KDE\0', 0),
            ('later entry replaces', b'XDG_SESSION_TYPE=wayland\0WAYLAND_DISPLAY=wayland-1\0'
                b'XDG_CURRENT_DESKTOP=KDE\0XDG_SESSION_TYPE=tty\0', 3),
            ('refused value', b'XDG_SESSION_TYPE=wayland\0WAYLAND_DISPLAY=wayland-1\0'
                b'XDG_CURRENT_DESKTOP=K D E\0', 3),
            ('no closing NUL', b'XDG_SESSION_TYPE=x11\0DISPLAY=:0\0DESKTOP_SESSION=mate', 0),
            ('empty file', b'', 1),
        ]
        for label, data, expected in file_cases:
            env_path = world.path('home', 'environ-file')
            with open(env_path, 'wb') as env_file:
                env_file.write(data)
            status, lines, _ = _judge(world, ['--judge-file', env_path])
            assert status == expected and len(lines) == 1, (label, status, lines)
        os.mkfifo(world.path('home', 'a-fifo'))
        for path in (world.path('home', 'no-such-file'), world.path('home', 'a-fifo'),
                     world.path('home')):
            status, lines, _ = _judge(world, ['--judge-file', path])
            assert status == 2 and lines[0].startswith('unreadable: '), (path, status, lines)
        assert world.calls() == [], world.calls()


def test_refused_arguments():
    """An empty argument, an unknown one, an extra one and a judge-file without a path are
    refused with status 2; the message shows no control character of the argument."""
    with GateWorld([step(0, [])]) as world:
        for args in ([''], ['--check', 'more'], ['--judge-file'], ['--judge-file', ''],
                     ['--judge-file', 'a', 'b'], ['--wait-forever'],
                     ['--check\x1b[31m\x07' + 'x' * 120]):
            status, lines, stderr = world.run_waiter(args=args, timeout=30)
            assert status == 2 and lines == [], (args, status, lines)
            assert stderr.count('\n') == 1 and 'use no argument' in stderr, (args, stderr)
            assert not any(ord(char) < 32 and char != '\n' for char in stderr), (args, stderr)
        assert "unknown argument '--wait-forever'" in world.run_waiter(
            args=['--wait-forever'], timeout=30)[2]
        assert world.calls() == [], world.calls()


def test_test_clock_only_with_the_test_word():
    """Without TOSHY_SESSION_ENV_TEST_ONLY the clock file is not read or moved (a soft shape
    takes 3 real seconds and the file stays as it was) and the X socket folder variable is
    ignored; a clock that is a link or missing is refused with a line and never created."""
    soft_env = ['XDG_SESSION_TYPE=wayland', 'WAYLAND_DISPLAY=wayland-3']
    with GateWorld([step(0, soft_env, sockets=['run:wayland-3'])]) as world:
        env = world.env()
        del env['TOSHY_SESSION_ENV_TEST_ONLY']
        proc = subprocess.run(['bash', WAITER_PATH], env=env, capture_output=True, text=True,
                              timeout=60, stdin=subprocess.DEVNULL)
        with open(world.path('clock'), encoding='utf-8') as clock_file:
            clock_after = clock_file.read().strip()
        assert proc.returncode == 3, (proc.returncode, proc.stdout)
        assert clock_after == str(world.clock_start), clock_after
    with GateWorld([step(0, ['XDG_SESSION_TYPE=tty', 'DISPLAY=:987'],
                         sockets=['x11:X987'])]) as world:
        env = world.env()
        del env['TOSHY_SESSION_ENV_TEST_ONLY']
        proc = subprocess.run(['bash', WAITER_PATH, '--check'], env=env, capture_output=True,
                              text=True, timeout=30, stdin=subprocess.DEVNULL)
        assert "X socket '/tmp/.X11-unix/X987'" in proc.stdout, proc.stdout
    for kind in ('link', 'missing'):
        with GateWorld([step(0, KDE_ENV, sockets=['run:wayland-0'])]) as world:
            clock_path = world.path('clock-' + kind)
            if kind == 'link':
                os.symlink(world.path('clock'), clock_path)
            env = world.env({'TOSHY_SESSION_ENV_TEST_CLOCK': clock_path})
            proc = subprocess.run(['bash', WAITER_PATH], env=env, capture_output=True,
                                  text=True, timeout=30, stdin=subprocess.DEVNULL)
            assert proc.returncode == 0, (kind, proc.stdout, proc.stderr)
            assert 'is not a regular file of this user' in proc.stderr, (kind, proc.stderr)
            assert os.path.lexists(clock_path) is (kind == 'link'), kind

# End of file #
