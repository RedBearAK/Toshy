#!/usr/bin/env python3
"""
tests/test_session_env_shared_rule.py

The session environment gate against what Toshy did before it, over a table of session shapes,
and the gate's socket rule against the companions' socket check:

  - For each shape (the logins measured in the login-start design notes, the shapes the gate's
    reviews found, and irregular ones), the gate's verdict ('tshysvc-session-env --check' in a
    stand-in world) is compared with the base's behaviour, built from the real code: the
    companions' ExecStartPre check (the line from the unit file), the config service's
    session-type and X server checks (the block cut from 'scripts/tshysvc-config', with a
    stand-in 'xset' that answers when the display's X socket is there or the display is
    remote), and the detection of 'toshy_common/env_context.py' (its session type, with the
    'ps ax' fallback from a stand-in listing). Wherever the base's start checks pass and the
    detection yields 'x11' or 'wayland' with a display (a display variable, or a display socket
    of this user's), the gate must not wait for good. Each shape also has the gate's expected
    verdict, so a change in the rule shows here.
  - 'companion_gate.wayland_display_up()' and the gate's script agree on whether
    WAYLAND_DISPLAY names a display that is up, over a table of names, files and owners; the
    Python check compares the owner with os.getuid() (a patched uid turns an own socket into
    someone else's).

Not modelled on the base side: the gamescope start condition (no shape is a gamescope session)
and the config's ExecStartPre loop (it always ends with status 0).
"""
__version__ = '20261223'

import io
import os
import sys
import stat
import shlex
import socket
import contextlib
import subprocess

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

from tests.session_env_standins import GateWorld, step, stat_owner_standin, WAITER_PATH
from tests.companion_gate_standins import SessionWorld, QUIET_LISTING, COSMIC_LISTING
from toshy_common import companion_gate
from toshy_common.env_context import EnvironmentInfo, detect_own_session, OWN_SESSION_LOCAL_DISPLAY

CONFIG_SCRIPT = os.path.join(SHIPPED_DIR, 'scripts', 'tshysvc-config')
COMPANION_UNIT = os.path.join(SHIPPED_DIR, 'systemd-user-service-units', 'toshy-wlroots-dbus.service')
ROOT_SOCKET_PATH = '/run/dbus/system_bus_socket'

# A stand-in 'xset': 'xset -q' answers when DISPLAY is remote, or local with its X socket in
# the world's X socket folder.
XSET_STANDIN = r'''#!/usr/bin/env bash
display="${DISPLAY:-}"
[[ -n "$display" ]] || exit 1
if [[ "$display" =~ ^(unix)?:([0-9]+)(\.[0-9]+)?$ ]]; then
    [[ -S "$GATE_WORLD/x11/X${BASH_REMATCH[2]}" ]]
    exit
fi
exit 0
'''
# A stand-in 'sleep' that ends the shell that called it: a check that would wait or retry ends
# there, with a status that is not 0.
ENDING_SLEEP_STANDIN = '#!/bin/sh\nkill -TERM "$PPID"\nexit 0\n'

R = '@RUNTIME@'

# label, session values (as the services would see them), sockets ('run:' / 'x11:'), owners
# of X sockets for 'stat' (uid; default this user), the 'ps ax' listing, the expected verdict.
SHAPES = [
    # Logins measured (login-start design notes) and their phases.
    ('KDE Wayland, complete', {'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-0',
        'DISPLAY': ':0', 'XDG_CURRENT_DESKTOP': 'KDE'}, ['run:wayland-0', 'x11:X0'], {},
        QUIET_LISTING, 'ready'),
    ('KDE early: type and desktop, no display yet', {'XDG_SESSION_TYPE': 'wayland',
        'XDG_CURRENT_DESKTOP': 'KDE'}, [], {}, QUIET_LISTING, 'wait'),
    ('Fedora COSMIC, complete', {'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-1',
        'DISPLAY': ':1', 'XDG_CURRENT_DESKTOP': 'COSMIC'}, ['run:wayland-1'], {},
        COSMIC_LISTING, 'ready'),
    ("Pop!_OS 'tty' phase before the compositor", {'XDG_SESSION_TYPE': 'tty',
        'XDG_CURRENT_DESKTOP': 'COSMIC'}, [], {}, QUIET_LISTING, 'wait'),
    ("Pop!_OS 'tty' phase with the compositor's socket", {'XDG_SESSION_TYPE': 'tty',
        'XDG_CURRENT_DESKTOP': 'COSMIC'}, ['run:wayland-1'], {}, COSMIC_LISTING, 'weak'),
    ("Pop!_OS 'tty' with the display variables", {'XDG_SESSION_TYPE': 'tty',
        'WAYLAND_DISPLAY': 'wayland-1', 'DISPLAY': ':1', 'XDG_CURRENT_DESKTOP': 'COSMIC'},
        ['run:wayland-1'], {}, COSMIC_LISTING, 'soft'),
    ('GNOME, the socket not there yet', {'XDG_SESSION_TYPE': 'wayland',
        'WAYLAND_DISPLAY': 'wayland-2', 'XDG_CURRENT_DESKTOP': 'GNOME'}, [], {}, QUIET_LISTING,
        'weak'),
    ('Xfce X11 with a root X server', {'XDG_SESSION_TYPE': 'x11', 'DISPLAY': ':0',
        'DESKTOP_SESSION': 'xfce'}, ['x11:X0'], {'x11:X0': 0}, QUIET_LISTING, 'ready'),
    ('MATE X11, own X server', {'XDG_SESSION_TYPE': 'x11', 'DISPLAY': ':0.0',
        'XDG_CURRENT_DESKTOP': 'MATE'}, ['x11:X0'], {}, QUIET_LISTING, 'ready'),
    ('ssh login, lingering manager', {'XDG_SESSION_TYPE': 'tty'}, [], {}, QUIET_LISTING, 'wait'),
    ('nothing imported', {}, [], {}, QUIET_LISTING, 'wait'),
    ('linger before login, a stale own socket', {}, ['run:wayland-0'], {}, QUIET_LISTING,
        'wait'),
    # The shapes the reviews found.
    ("startx: type 'tty', DISPLAY, a root X socket", {'XDG_SESSION_TYPE': 'tty',
        'DISPLAY': ':0', 'XDG_CURRENT_DESKTOP': 'i3'}, ['x11:X0'], {'x11:X0': 0},
        QUIET_LISTING, 'soft'),
    ("type 'unspecified', DISPLAY without its X socket", {'XDG_SESSION_TYPE': 'unspecified',
        'DISPLAY': ':0', 'XDG_CURRENT_DESKTOP': 'XFCE'}, [], {}, QUIET_LISTING, 'weak'),
    ("type 'wayland', no WAYLAND_DISPLAY, 'wayland-1' there", {'XDG_SESSION_TYPE': 'wayland',
        'XDG_CURRENT_DESKTOP': 'KDE'}, ['run:wayland-1'], {}, QUIET_LISTING, 'weak'),
    # Irregular ones.
    ('sway from a console', {'XDG_SESSION_TYPE': 'tty', 'WAYLAND_DISPLAY': 'wayland-1',
        'XDG_CURRENT_DESKTOP': 'sway'}, ['run:wayland-1'], {}, QUIET_LISTING, 'soft'),
    ('river, no desktop name', {'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-3'},
        ['run:wayland-3'], {}, QUIET_LISTING, 'soft'),
    ('labwc with no type', {'WAYLAND_DISPLAY': 'wayland-2',
        'XDG_CURRENT_DESKTOP': 'labwc:wlroots'}, ['run:wayland-2'], {}, QUIET_LISTING, 'soft'),
    ("type 'mir'", {'XDG_SESSION_TYPE': 'mir', 'WAYLAND_DISPLAY': 'wayland-4',
        'XDG_CURRENT_DESKTOP': 'Lomiri'}, ['run:wayland-4'], {}, QUIET_LISTING, 'soft'),
    ('startx with no type, own X socket', {'DISPLAY': ':3'}, ['x11:X3'], {}, QUIET_LISTING,
        'soft'),
    ('X11 without a desktop name, no X socket', {'XDG_SESSION_TYPE': 'x11', 'DISPLAY': ':0'},
        [], {}, QUIET_LISTING, 'soft'),
    ("type 'x11', no DISPLAY, an own X socket", {'XDG_SESSION_TYPE': 'x11',
        'DESKTOP_SESSION': 'openbox'}, ['x11:X4'], {}, QUIET_LISTING, 'weak'),
    ('ssh with X forwarding imported', {'XDG_SESSION_TYPE': 'tty',
        'DISPLAY': 'localhost:10.0'}, [], {}, QUIET_LISTING, 'weak'),
    ('WAYLAND_DISPLAY naming a plain file', {'XDG_SESSION_TYPE': 'wayland',
        'WAYLAND_DISPLAY': 'wayland-7', 'XDG_CURRENT_DESKTOP': 'GNOME'}, [], {},
        QUIET_LISTING, 'weak'),
    ('a WAYLAND_DISPLAY with a newline beside an own socket', {'XDG_SESSION_TYPE': 'wayland',
        'WAYLAND_DISPLAY': 'wayland-0\n', 'XDG_CURRENT_DESKTOP': 'KDE'}, ['run:wayland-0'], {},
        QUIET_LISTING, 'weak'),
    ('no type, DISPLAY without its X socket', {'DISPLAY': ':7', 'XDG_CURRENT_DESKTOP': 'i3'},
        [], {}, QUIET_LISTING, 'wait'),
    ('an absolute WAYLAND_DISPLAY, no desktop name', {'XDG_SESSION_TYPE': 'wayland',
        'WAYLAND_DISPLAY': f'{R}/wl-own'}, ['run:wl-own'], {}, QUIET_LISTING, 'soft'),
    ("type 'tty', a WAYLAND_DISPLAY with a slash", {'XDG_SESSION_TYPE': 'tty',
        'WAYLAND_DISPLAY': 'sub/wayland-1', 'XDG_CURRENT_DESKTOP': 'GNOME'}, [], {},
        QUIET_LISTING, 'weak'),
    ("type 'tty', DISPLAY whose X socket is someone else's", {'XDG_SESSION_TYPE': 'tty',
        'DISPLAY': ':5', 'XDG_CURRENT_DESKTOP': 'i3'}, ['x11:X5'], {'x11:X5': 'other'},
        QUIET_LISTING, 'weak'),
]


def _manager_line(name, value):
    """How 'systemctl --user show-environment' prints a value: the $'...' form for one with a
    newline (systemd 259 and later)."""
    if '\n' in value:
        return f"{name}=$'{value.replace(chr(10), chr(92) + 'n')}'"
    return f'{name}={value}'


def _gate_verdict(env, sockets, owners):
    plain = ['run:wayland-7'] if env.get('WAYLAND_DISPLAY') == 'wayland-7' else []
    lines = [_manager_line(name, value) for name, value in env.items()]
    with GateWorld([step(0, lines, sockets=sockets, plain=plain)]) as world:
        if owners:
            stat_owner_standin(world, {name: (os.getuid() + 4242 if owner == 'other' else owner)
                                       for name, owner in owners.items()})
        status, out_lines, _ = world.run_waiter(args=('--check',), timeout=30)
    assert len(out_lines) == 1, out_lines
    if status == 0:
        return 'ready', out_lines[0]
    if status == 1:
        return 'wait', out_lines[0]
    assert status == 3, (status, out_lines)
    for kind in ('soft', 'weak'):
        if out_lines[0].startswith(f'settling: {kind}-ready'):
            return kind, out_lines[0]
    raise AssertionError(out_lines)


def _config_check_block():
    """The config service's session-type and X server checks of 'tshysvc-config'."""
    with open(CONFIG_SCRIPT, encoding='utf-8') as script_file:
        text = script_file.read()
    start = text.index('# Check if the desktop session is X11')
    end = text.index('if command -v xwaykeyz >/dev/null 2>&1')
    return text[start:end]


def _companion_check():
    """The script of the companions' ExecStartPre line, from a unit file."""
    with open(COMPANION_UNIT, encoding='utf-8') as unit_file:
        for line in unit_file:
            if line.startswith('ExecStartPre='):
                words = shlex.split(line.partition('=')[2])
                assert words[:3] == ['/usr/bin/env', 'bash', '-c'], words
                return words[3]
    raise AssertionError('no ExecStartPre line')


def _base_checks_pass(env, sockets):
    """Whether the companions' and the config's start checks pass, run for real in a world with
    the shape's X sockets and stand-ins for 'xset' and 'sleep'."""
    with GateWorld([step(0, [], sockets=sockets)]) as world:
        for tool_name, text in (('xset', XSET_STANDIN), ('sleep', ENDING_SLEEP_STANDIN)):
            tool_path = world.path('bin', tool_name)
            with open(tool_path, 'w', encoding='utf-8') as tool_file:
                tool_file.write(text)
            os.chmod(tool_path, 0o755)
        world.run_waiter(args=('--check',), timeout=30)       # makes the sockets
        run_env = world.env(clock=False)
        run_env.update({name: value.replace(R, world.path('runtime'))
                        for name, value in env.items()})
        statuses = []
        for script in (_companion_check(), _config_check_block()):
            proc = subprocess.run(['bash', '-c', script], env=run_env, capture_output=True,
                                  text=True, timeout=30, stdin=subprocess.DEVNULL)
            statuses.append(proc.returncode)
    return all(status == 0 for status in statuses)


def _base_detection(env, sockets, listing):
    """The session type env_context detects, and whether there is a display: a display
    variable (detect_own_session), or a display socket of this user's."""
    wayland_names = [name.partition(':')[2] for name in sockets if name.startswith('run:')]
    x_names = [name.partition(':')[2] for name in sockets if name.startswith('x11:')]
    with SessionWorld(env={}, wayland_sockets=wayland_names, x_sockets=x_names,
                      listing=listing) as world:
        session_env = {name: value.replace(R, world.runtime_path) for name, value in env.items()}
        os.environ.update(session_env)
        info = EnvironmentInfo()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            info._get_session_type()
        display_variable = detect_own_session(session_env) == OWN_SESSION_LOCAL_DISPLAY
    own_socket = any(name.startswith('wayland-') for name in wayland_names) or bool(x_names)
    return info.SESSION_TYPE, display_variable or own_socket


def test_gate_never_waits_for_good_where_the_base_would_start():
    assert len(SHAPES) >= 25, len(SHAPES)
    rows = []
    base_starting = 0
    for label, env, sockets, owners, listing, expected in SHAPES:
        verdict, line = _gate_verdict(env, sockets, owners)
        base_pass = _base_checks_pass(env, sockets)
        detected_type, has_display = _base_detection(env, sockets, listing)
        base_starts = base_pass and detected_type in ('x11', 'wayland') and has_display
        base_starting += base_starts
        rows.append((label, verdict, base_pass, detected_type, has_display))
        assert not (base_starts and verdict == 'wait'), (label, verdict, line)
        assert verdict == expected, (label, verdict, expected, line)
    table = '\n'.join(f'{label:58} gate {verdict:5}  base checks {str(base_pass):5}  '
                      f'detects {detected_type!s:13} display {has_display}'
                      for label, verdict, base_pass, detected_type, has_display in rows)
    print(table)
    assert base_starting >= 15, table


# The socket check of the companions and the gate's script, on the same shapes.

def _waiter_says_up(world, display_value, runtime_value):
    env = world.env(clock=False)
    env.update({'XDG_SESSION_TYPE': 'wayland', 'XDG_CURRENT_DESKTOP': 'KDE'})
    if runtime_value is None:
        env.pop('XDG_RUNTIME_DIR', None)
    else:
        env['XDG_RUNTIME_DIR'] = runtime_value
    if display_value is not None:
        env['WAYLAND_DISPLAY'] = display_value
    proc = subprocess.run(['bash', WAITER_PATH, '--judge-self'], env=env, capture_output=True,
                          text=True, timeout=30, stdin=subprocess.DEVNULL)
    assert proc.returncode in (0, 1, 3), (proc.returncode, proc.stdout, proc.stderr)
    return proc.returncode == 0


def test_socket_check_agrees_with_the_waiter():
    """For each WAYLAND_DISPLAY shape, wayland_display_up() is True exactly when the gate's
    script finds that display up (a full ready with type 'wayland' and a desktop name)."""
    with GateWorld([step(0, [])]) as world:
        runtime = world.path('runtime')
        for name in ('wayland-1', 'wayland..2', 'wl-elsewhere', 'wayland-4.lock', 'wayland 5',
                     'wayland-\u00e9'):
            sock = socket.socket(socket.AF_UNIX)
            sock.bind(os.path.join(runtime if name != 'wl-elsewhere' else world.path('home'),
                                   name))
            sock.close()
        with open(os.path.join(runtime, 'wayland-6'), 'w', encoding='utf-8') as plain_file:
            plain_file.write('a plain file')
        os.symlink('wayland-1', os.path.join(runtime, 'wayland-link'))
        shapes = [
            ('wayland-1', runtime, True),
            ('wayland..2', runtime, True),
            (world.path('home', 'wl-elsewhere'), runtime, True),
            (world.path('home', 'wl-elsewhere'), None, True),
            ('wayland-1', None, False),
            ('wayland-1', 'relative/runtime', False),
            ('wayland-3', runtime, False),
            ('wayland-6', runtime, False),
            ('wayland-link', runtime, False),
            ('wayland-4.lock', runtime, False),
            ('sub/wayland-1', runtime, False),
            ('', runtime, False),
            (None, runtime, False),
            ('wayland 5', runtime, False),
            ('wayland-\u00e9', runtime, False),
            ('w' * 201, runtime, False),
        ]
        if os.path.exists(ROOT_SOCKET_PATH) and stat.S_ISSOCK(os.lstat(ROOT_SOCKET_PATH).st_mode) \
                and os.lstat(ROOT_SOCKET_PATH).st_uid != os.getuid():
            shapes.append((ROOT_SOCKET_PATH, runtime, False))
        for display_value, runtime_value, expected in shapes:
            environ = {}
            if display_value is not None:
                environ['WAYLAND_DISPLAY'] = display_value
            if runtime_value is not None:
                environ['XDG_RUNTIME_DIR'] = runtime_value
            python_says = companion_gate.wayland_display_up(environ)
            waiter_says = _waiter_says_up(world, display_value, runtime_value)
            assert python_says is expected and waiter_says is expected, \
                (display_value, runtime_value, python_says, waiter_says)


def test_socket_check_compares_the_owner(monkeypatch):
    """An own socket counts as someone else's when os.getuid() names another user."""
    with GateWorld([step(0, [])]) as world:
        sock = socket.socket(socket.AF_UNIX)
        sock.bind(world.path('runtime', 'wayland-1'))
        sock.close()
        environ = {'WAYLAND_DISPLAY': 'wayland-1', 'XDG_RUNTIME_DIR': world.path('runtime')}
        assert companion_gate.wayland_display_up(environ) is True
        monkeypatch.setattr(companion_gate.os, 'getuid', lambda: os.geteuid() + 4242)
        assert companion_gate.wayland_display_up(environ) is False

# End of file #
