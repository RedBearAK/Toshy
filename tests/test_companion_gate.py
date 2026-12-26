#!/usr/bin/env python3
"""
tests/test_companion_gate.py

Checks the companion gate ('toshy_common/companion_gate.py'), the start decision every window
context D-Bus service (COSMIC, KWin, Polo, wlroots) goes through:

  - the verdict for each step of the two login sequences seen in guests (COSMIC: 'tty' with
    the desktop name, then the display variables, then 'wayland'; KDE: 'wayland' with the
    desktop name, then the display variables), run through the real environment detection
    in a made-up session (see 'companion_gate_standins.py');
  - sessions that work on main and must start the same way: a compositor started from a text
    console ('tty' plus WAYLAND_DISPLAY for the whole session), a bare compositor without a
    desktop name, X11 with DISPLAY only, Wayland with WAYLAND_DISPLAY only, an XWayland
    session, a display variable without a session type;
  - odd values: empty strings, 'tty', 'mir', values that are not strings;
  - the evidence record and its one log line, and that gathering it cannot raise;
  - gate_companion(): output of the detection held back for "too early", the exit status.

Runnable standalone (accumulates a score in main) and collectable by pytest (each test asserts
and returns a bool).
"""
__version__ = '20261223'

import io
import os
import sys
import contextlib

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

from tests.companion_gate_standins import (SessionWorld, QUIET_LISTING, COSMIC_LISTING,
                                           report, finish)
from toshy_common import companion_gate
from toshy_common.env_context import EnvironmentContext, detect_environment
from toshy_common.companion_gate import (companion_verdict, gate_companion,
                                         gather_session_evidence, too_early_line,
                                         VERDICT_START, VERDICT_NOT_MINE, VERDICT_TOO_EARLY,
                                         TOO_EARLY_EXIT_STATUS, TOO_EARLY_CANARY)

COMPANIONS = ('cosmic', 'kwin', 'polo', 'wlroots')
START, NOT_MINE, TOO_EARLY = VERDICT_START, VERDICT_NOT_MINE, VERDICT_TOO_EARLY


def _verdicts_in(world_kwargs):
    """The verdict of each companion for the session SessionWorld(**world_kwargs) makes, with
    the real detection; also the resolved context."""
    with SessionWorld(**world_kwargs), contextlib.redirect_stdout(io.StringIO()):
        env_ctx = detect_environment()
    return {name: companion_verdict(name, env_ctx).kind for name in COMPANIONS}, env_ctx


def _check_sessions(name_str, cases):
    print(name_str)
    results_lst = []
    for label_str, world_kwargs, expected in cases:
        verdicts, env_ctx = _verdicts_in(world_kwargs)
        results_lst.append(report(
            f"{label_str}: {verdicts} (resolved {env_ctx.SESSION_TYPE!r}, "
            f"{env_ctx.DESKTOP_ENV!r}, {env_ctx.WINDOW_MGR!r})", verdicts == expected))
    return finish(name_str, results_lst)


COSMIC_PROCESSES = ('cosmic-comp', 'cosmic-panel', 'Xwayland')
KDE_PROCESSES = ('plasmashell', 'kwin_wayland', 'Xwayland', 'ksmserver')


def test_cosmic_login_sequence() -> bool:
    """COSMIC as seen on Pop!_OS: 'tty' and the desktop name, then the display variables, then
    'wayland'. The first step resolves to 'wayland' when the process listing shows a Wayland
    program (the reproduced case: COSMIC starts and then cannot connect), and to nothing
    usable when it does not."""
    first_vars = {'XDG_SESSION_TYPE': 'tty', 'XDG_CURRENT_DESKTOP': 'COSMIC'}
    second_vars = dict(first_vars, WAYLAND_DISPLAY='wayland-1', DISPLAY=':1')
    third_vars = dict(second_vars, XDG_SESSION_TYPE='wayland')
    cases = [
        ('first step, Xwayland in the listing', dict(env=first_vars, processes=COSMIC_PROCESSES,
            listing=COSMIC_LISTING),
            {'cosmic': START, 'kwin': NOT_MINE, 'polo': NOT_MINE, 'wlroots': START}),
        ('first step, nothing Wayland in the listing', dict(env=first_vars,
            processes=COSMIC_PROCESSES, listing=QUIET_LISTING),
            dict.fromkeys(COMPANIONS, TOO_EARLY)),
        ('second step, display variables while still tty', dict(env=second_vars,
            processes=COSMIC_PROCESSES),
            {'cosmic': START, 'kwin': NOT_MINE, 'polo': NOT_MINE, 'wlroots': START}),
        ('third step, wayland', dict(env=third_vars, processes=COSMIC_PROCESSES),
            {'cosmic': START, 'kwin': NOT_MINE, 'polo': NOT_MINE, 'wlroots': START}),
    ]
    return _check_sessions('test_cosmic_login_sequence', cases)


def test_kde_login_sequence() -> bool:
    """KDE: 'wayland' with the desktop names first, the display variables about 0.2 s later.
    The KWin companion starts at both steps as on main; before 'kwin_wayland' shows in the
    process list it is too early for KWin and positively not the others' session."""
    first_vars = {'XDG_SESSION_TYPE': 'wayland', 'XDG_CURRENT_DESKTOP': 'KDE',
                  'XDG_SESSION_DESKTOP': 'KDE', 'KDE_SESSION_VERSION': '6'}
    second_vars = dict(first_vars, WAYLAND_DISPLAY='wayland-0', DISPLAY=':0')
    cases = [
        ('first step', dict(env=first_vars, processes=KDE_PROCESSES),
            {'cosmic': NOT_MINE, 'kwin': START, 'polo': NOT_MINE, 'wlroots': START}),
        ('second step', dict(env=second_vars, processes=KDE_PROCESSES),
            {'cosmic': NOT_MINE, 'kwin': START, 'polo': NOT_MINE, 'wlroots': START}),
        ('first step, kwin_wayland not running yet', dict(env=first_vars,
            processes=('plasmashell', 'ksmserver')),
            {'cosmic': NOT_MINE, 'kwin': TOO_EARLY, 'polo': NOT_MINE, 'wlroots': START}),
    ]
    return _check_sessions('test_kde_login_sequence', cases)


def test_sessions_that_start_as_on_main() -> bool:
    """Sessions that work on main keep the same verdicts: no "too early" for the companion
    that serves them, and "not mine" from positive information for the others."""
    cases = [
        ('compositor started from a text console (tty plus WAYLAND_DISPLAY)',
            dict(env={'XDG_SESSION_TYPE': 'tty', 'WAYLAND_DISPLAY': 'wayland-1',
                      'XDG_CURRENT_DESKTOP': 'sway'}, processes=('sway', 'waybar')),
            {'cosmic': NOT_MINE, 'kwin': NOT_MINE, 'polo': NOT_MINE, 'wlroots': START}),
        ('bare compositor without a desktop name',
            dict(env={'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-1'},
                 processes=('river', 'foot')),
            {'cosmic': NOT_MINE, 'kwin': NOT_MINE, 'polo': NOT_MINE, 'wlroots': START}),
        ('bare compositor from a text console, no desktop name',
            dict(env={'XDG_SESSION_TYPE': 'tty', 'WAYLAND_DISPLAY': 'wayland-3'},
                 processes=('labwc',)),
            {'cosmic': NOT_MINE, 'kwin': NOT_MINE, 'polo': NOT_MINE, 'wlroots': START}),
        ('display variable without a session type',
            dict(env={'WAYLAND_DISPLAY': 'wayland-2', 'XDG_CURRENT_DESKTOP': 'Hyprland'},
                 processes=('Hyprland',)),
            {'cosmic': NOT_MINE, 'kwin': NOT_MINE, 'polo': NOT_MINE, 'wlroots': START}),
        ('X11 with DISPLAY only', dict(env={'XDG_SESSION_TYPE': 'x11', 'DISPLAY': ':0',
            'XDG_CURRENT_DESKTOP': 'XFCE'}, processes=('xfwm4', 'Xorg')),
            dict.fromkeys(COMPANIONS, NOT_MINE)),
        ('Wayland with WAYLAND_DISPLAY only', dict(env={'XDG_SESSION_TYPE': 'wayland',
            'WAYLAND_DISPLAY': 'wayland-0', 'XDG_CURRENT_DESKTOP': 'GNOME'},
            processes=('gnome-shell',)),
            {'cosmic': NOT_MINE, 'kwin': NOT_MINE, 'polo': NOT_MINE, 'wlroots': START}),
        ('XWayland session', dict(env={'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-1',
            'DISPLAY': ':1', 'XDG_CURRENT_DESKTOP': 'niri'}, processes=('niri', 'Xwayland')),
            {'cosmic': NOT_MINE, 'kwin': NOT_MINE, 'polo': NOT_MINE, 'wlroots': START}),
        ('Polo', dict(env={'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-0',
            'XDG_CURRENT_DESKTOP': 'MATE'}, processes=('polo', 'mate-panel')),
            {'cosmic': NOT_MINE, 'kwin': NOT_MINE, 'polo': START, 'wlroots': START}),
        ('LXQt on kwin_wayland', dict(env={'XDG_SESSION_TYPE': 'wayland',
            'WAYLAND_DISPLAY': 'wayland-0', 'XDG_CURRENT_DESKTOP': 'LXQt'},
            processes=('lxqt-panel', 'kwin_wayland')),
            {'cosmic': NOT_MINE, 'kwin': START, 'polo': NOT_MINE, 'wlroots': START}),
        ('LXQt on labwc', dict(env={'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-0',
            'XDG_CURRENT_DESKTOP': 'LXQt'}, processes=('labwc',)),
            {'cosmic': NOT_MINE, 'kwin': NOT_MINE, 'polo': NOT_MINE, 'wlroots': START}),
    ]
    return _check_sessions('test_sessions_that_start_as_on_main', cases)


def test_sessions_too_early() -> bool:
    """Sessions that cannot be told yet: the companions whose gate needs what is missing get
    "too early"; nothing here is a clean exit 0 that rests on absence."""
    cases = [
        ('empty strings everywhere', dict(env={'XDG_SESSION_TYPE': '', 'WAYLAND_DISPLAY': '',
            'DISPLAY': '', 'XDG_CURRENT_DESKTOP': ''}),
            dict.fromkeys(COMPANIONS, TOO_EARLY)),
        ("'tty' and nothing else (text console)", dict(env={'XDG_SESSION_TYPE': 'tty'}),
            dict.fromkeys(COMPANIONS, TOO_EARLY)),
        ("'mir' without a display variable", dict(env={'XDG_SESSION_TYPE': 'mir',
            'XDG_CURRENT_DESKTOP': 'Miriway'}, processes=('miriway-shell',)),
            dict.fromkeys(COMPANIONS, TOO_EARLY)),
        ('Wayland without any desktop or window manager identified',
            dict(env={'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-4'},
                 processes=('foot', 'waybar')),
            {'cosmic': TOO_EARLY, 'kwin': TOO_EARLY, 'polo': TOO_EARLY, 'wlroots': START}),
        ('MATE before polo runs', dict(env={'XDG_SESSION_TYPE': 'wayland',
            'WAYLAND_DISPLAY': 'wayland-0', 'XDG_CURRENT_DESKTOP': 'MATE'},
            processes=('mate-panel',)),
            {'cosmic': NOT_MINE, 'kwin': NOT_MINE, 'polo': TOO_EARLY, 'wlroots': START}),
        ('MATE on wayfire', dict(env={'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-0',
            'XDG_CURRENT_DESKTOP': 'MATE'}, processes=('wayfire', 'mate-panel')),
            {'cosmic': NOT_MINE, 'kwin': NOT_MINE, 'polo': NOT_MINE, 'wlroots': START}),
    ]
    return _check_sessions('test_sessions_too_early', cases)


def _ctx(session_type, desktop_env, window_mgr):
    return EnvironmentContext(SESSION_TYPE=session_type, DESKTOP_ENV=desktop_env,
                              WINDOW_MGR=window_mgr)


def test_verdict_odd_values() -> bool:
    print('test_verdict_odd_values')
    cases = [
        ('cosmic', _ctx(None, 'cosmic', 'cosmic-comp'), TOO_EARLY),
        ('cosmic', _ctx(7, 'cosmic', 'cosmic-comp'), TOO_EARLY),
        ('wlroots', _ctx('  Wayland ', None, None), START),
        ('cosmic', _ctx('wayland', ' COSMIC', 7), START),
        ('cosmic', _ctx('wayland', 'none_detected', 'cosmic-comp'), TOO_EARLY),
        ('cosmic', _ctx('wayland', 'none_detected', 'wm_unidentified_by_logic'), TOO_EARLY),
        ('cosmic', _ctx('wayland', '', 'sway'), NOT_MINE),
        ('kwin', _ctx('wayland', 'kde', ''), TOO_EARLY),
        ('kwin', _ctx('wayland', 'kde', 'kwin_x11'), NOT_MINE),
        ('kwin', _ctx('wayland', 'gnome', None), NOT_MINE),
        ('polo', _ctx('wayland', b'mate', None), TOO_EARLY),
        ('polo', _ctx('x11', 'mate', 'marco'), NOT_MINE),
        ('wlroots', _ctx('none_detected', 'sway', 'sway'), TOO_EARLY),
        ('no-such-companion', _ctx('wayland', 'cosmic', 'cosmic-comp'), TOO_EARLY),
        ('kwin', None, TOO_EARLY),
    ]
    results_lst = []
    for companion, env_ctx, expected in cases:
        verdict = companion_verdict(companion, env_ctx)
        results_lst.append(report(f'{companion} with {env_ctx!r}: {verdict!r}',
                                  verdict.kind == expected and isinstance(verdict.reason, str)
                                  and '\n' not in verdict.reason))
    return finish('test_verdict_odd_values', results_lst)


def test_evidence_record() -> bool:
    """The evidence record for the four cases the owner named, and the 'unknown' cases."""
    print('test_evidence_record')
    results_lst = []
    tty_vars = {'XDG_SESSION_TYPE': 'tty', 'XDG_CURRENT_DESKTOP': 'COSMIC'}
    with SessionWorld(env=tty_vars, processes=COSMIC_PROCESSES, wayland_sockets=('wayland-1',),
                      x_sockets=('X1', 'X0')):
        socket_present = gather_session_evidence()
    results_lst.append(report(f'tty with a socket present: {socket_present!r}',
        socket_present.session_type_var == 'tty' and socket_present.desktop_var == 'COSMIC'
        and socket_present.wayland_sockets == ('wayland-1',)
        and socket_present.x_sockets == ('X0', 'X1')
        and socket_present.compositors == ('cosmic-comp', 'Xwayland')))
    with SessionWorld(env=tty_vars):
        no_socket = gather_session_evidence()
    results_lst.append(report(f'tty with none (a plain file and a lock named wayland-*, no X '
                              f'folder): {no_socket!r}',
        no_socket.wayland_sockets == () and no_socket.x_sockets == ()
        and no_socket.compositors == ()))
    with SessionWorld(env={}, processes=('waybar', 'niri', 'foot')):
        empty_type = gather_session_evidence()
    results_lst.append(report(f"empty type with a compositor process (another user's "
                              f"kwin_wayland and a zombie sway left out): {empty_type!r}",
        empty_type.session_type_var == '' and empty_type.compositors == ('niri',)))
    for mode in ('unreadable', 'missing', False):
        with SessionWorld(env=tty_vars, wayland_sockets=('wayland-0',), runtime_dir=mode):
            unknown_runtime = gather_session_evidence()
            text = unknown_runtime.describe()
        results_lst.append(report(f'runtime folder {mode!r}: {unknown_runtime.wayland_sockets!r}',
            unknown_runtime.wayland_sockets is None and 'Wayland sockets: unknown' in text))
    held = io.StringIO()
    with SessionWorld(env=tty_vars, proc_unreadable=True), contextlib.redirect_stdout(held):
        no_proc = gather_session_evidence()
    results_lst.append(report(f'unreadable process list: {no_proc.compositors!r}, '
                              f'printed {held.getvalue()!r}',
        no_proc.compositors is None and held.getvalue() == ''
        and 'compositor processes: unknown' in no_proc.describe()))
    return finish('test_evidence_record', results_lst)


def test_evidence_never_raises() -> bool:
    print('test_evidence_never_raises')
    results_lst = []

    class _ExplodingEnviron(dict):
        def get(self, *args):
            raise RuntimeError('environ broke')

    broken = gather_session_evidence(environ=_ExplodingEnviron())
    results_lst.append(report(f'an environment that raises: {broken!r}',
        broken.wayland_sockets is None and 'unknown' in broken.describe()))
    with SessionWorld(env={}, processes=('kwin_wayland',)):
        companion_gate.X11_SOCKET_DIR = ['not a path']     # the world puts it back
        odd_dir = gather_session_evidence(environ={'XDG_RUNTIME_DIR': '\0bad'})
    results_lst.append(report(f'a NUL in the runtime folder, a list as the X folder: {odd_dir!r}',
        odd_dir.wayland_sockets is None and odd_dir.x_sockets is None
        and odd_dir.compositors == ('kwin_wayland',)))
    return finish('test_evidence_never_raises', results_lst)


def test_too_early_line() -> bool:
    print('test_too_early_line')
    results_lst = []
    tty_vars = {'XDG_SESSION_TYPE': 'tty', 'XDG_CURRENT_DESKTOP': "KDE\nInjected 'line'"}
    with SessionWorld(env=dict(tty_vars, INVOCATION_ID='0123abcd'), wayland_sockets=('wayland-0',)):
        unit_line = too_early_line('TOSHY_TEST_SVC', 'testing the line')
    with SessionWorld(env=tty_vars):
        hand_line = too_early_line('TOSHY_TEST_SVC', 'testing the line')
    for label_str, line, next_step in (('started by systemd', unit_line, 'systemd will start the service again'),
                                       ('started by hand', hand_line, 'start it again once the desktop')):
        results_lst.append(report(f'{label_str}: {line}',
            '\n' not in line and line.startswith('TOSHY_TEST_SVC: Too early to start: testing the line.')
            and f'status {TOO_EARLY_EXIT_STATUS}' in line and next_step in line
            and "XDG_SESSION_TYPE='tty'" in line and "'KDE\\nInjected 'line''" in line))
    results_lst.append(report('the Wayland socket is named in the line', "'wayland-0'" in unit_line))
    results_lst.append(report('the canary only on a start by systemd (the gate is not in front of a '
                              'start by hand)',
        unit_line.endswith(TOO_EARLY_CANARY) and 'canary' not in hand_line))
    results_lst.append(report('the canary says the line fired after the session environment gate '
                              'let the services through, not that the gate should have waited',
        TOO_EARLY_CANARY.endswith('fired after the session environment gate let the services '
                                  'through.') and 'should have waited' not in TOO_EARLY_CANARY))
    return finish('test_too_early_line', results_lst)


def test_gate_companion_output_and_status() -> bool:
    print('test_gate_companion_output_and_status')
    results_lst = []

    def detecting(env_ctx):
        def detect():
            print('(EE) detection talks')
            return env_ctx
        return detect

    for label_str, companion, env_ctx, expected in (
            ('start', 'cosmic', _ctx('wayland', 'cosmic', 'cosmic-comp'), START),
            ('not mine', 'polo', _ctx('wayland', 'gnome', 'gnome-shell'), NOT_MINE)):
        held, logged = io.StringIO(), []
        with contextlib.redirect_stdout(held):
            verdict, returned_ctx = gate_companion(companion, detecting(env_ctx), logged.append, 'PFX')
        results_lst.append(report(f'{label_str}: detection output printed, nothing logged',
            verdict.kind == expected and returned_ctx is env_ctx and logged == []
            and held.getvalue() == '(EE) detection talks\n'))

    with SessionWorld(env={'XDG_SESSION_TYPE': 'tty'}, wayland_sockets=('wayland-1',)):
        held, logged = io.StringIO(), []
        exit_code = None
        with contextlib.redirect_stdout(held):
            try:
                gate_companion('kwin', detect_environment, logged.append, 'TOSHY_KWIN_DBUS_SVC')
            except SystemExit as exit_err:
                exit_code = exit_err.code
    results_lst.append(report(f'too early with the real detection: exit {exit_code!r}, one line '
                              f'{logged!r}, printed {held.getvalue()!r}',
        exit_code == TOO_EARLY_EXIT_STATUS and len(logged) == 1 and held.getvalue() == ''
        and "the session type resolved to 'tty'" in logged[0] and "'wayland-1'" in logged[0]))

    def failing_detect():
        print('(EE) detection talks, then fails')
        raise RuntimeError('detection broke')

    held, raised = io.StringIO(), None
    with contextlib.redirect_stdout(held):
        try:
            gate_companion('wlroots', failing_detect, lambda line: None, 'PFX')
        except RuntimeError as detect_err:
            raised = detect_err
    results_lst.append(report('detection that raises: its output printed, the error goes on',
        isinstance(raised, RuntimeError) and 'detection talks, then fails' in held.getvalue()))
    return finish('test_gate_companion_output_and_status', results_lst)


UNIT_DIR = os.path.join(SHIPPED_DIR, 'systemd-user-service-units')
COMPANION_UNITS = ('toshy-cosmic-dbus.service', 'toshy-kwin-dbus.service',
                   'toshy-polo-dbus.service', 'toshy-wlroots-dbus.service')
EMPTY_TYPE_PRE_STEP = ("ExecStartPre=/usr/bin/env bash -c 'if [ -z \"$XDG_SESSION_TYPE\" ]; "
                       "then echo \"Toshy start canary: the empty session type check fired "
                       "(XDG_SESSION_TYPE is empty at this start) after the session environment "
                       "gate let the services through.\"; sleep 3; exit 1; fi'")


def test_units_restart_too_early() -> bool:
    """The "too early" status is non-zero and each companion unit restarts on it, often enough
    for two minutes of "too early" starts at the shortest try (RestartSec plus one second),
    and the ExecStartPre step that holds 'default.target' back is still there unchanged."""
    print('test_units_restart_too_early')
    results_lst = [report(f'the status is 75 (got {TOO_EARLY_EXIT_STATUS!r})',
                          TOO_EARLY_EXIT_STATUS == 75)]
    for unit_name in COMPANION_UNITS:
        with open(os.path.join(UNIT_DIR, unit_name), encoding='utf-8') as unit_file:
            unit_lines = [line.strip() for line in unit_file if not line.lstrip().startswith('#')]
        values = {}
        for line in unit_lines:
            key, sep, value = line.partition('=')
            if sep and key not in values:
                values[key] = value
        prevented = values.get('RestartPreventExitStatus', '').split()
        try:
            restart_secs = float(values.get('RestartSec', 'x'))
            burst = int(values.get('StartLimitBurst', 'x'))
            interval_secs = int(values.get('StartLimitIntervalSec', 'x'))
        except ValueError:
            restart_secs = burst = interval_secs = 0
        results_lst.append(report(
            f"{unit_name}: Restart={values.get('Restart')!r}, prevented {prevented}, "
            f"RestartSec={restart_secs}, {burst} starts in {interval_secs} s",
            values.get('Restart') == 'on-failure' and str(TOO_EARLY_EXIT_STATUS) not in prevented
            and restart_secs == 5 and burst * (restart_secs + 1) >= 120 and interval_secs >= 120
            and EMPTY_TYPE_PRE_STEP in unit_lines))
    return finish('test_units_restart_too_early', results_lst)


def main() -> int:
    results_lst = []
    for test_func in (test_units_restart_too_early, test_cosmic_login_sequence,
                      test_kde_login_sequence,
                      test_sessions_that_start_as_on_main, test_sessions_too_early,
                      test_verdict_odd_values, test_evidence_record, test_evidence_never_raises,
                      test_too_early_line, test_gate_companion_output_and_status):
        try:
            results_lst.append(test_func())
        except AssertionError as assert_err:
            print(f'  {assert_err}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
