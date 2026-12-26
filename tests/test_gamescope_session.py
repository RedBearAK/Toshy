#!/usr/bin/env python3
"""
tests/test_gamescope_session.py

Checks 'toshy_common/gamescope_session.py', the one definition of "the user's session is a
gamescope session" ("Game Mode"), and what env_context and the default configs make of such
a session:

  - names_gamescope() and env_desktop_name() on the names the display managers give (SDDM:
    'gamescope'; LightDM and GDM: the session file's name) and on odd values.
  - session_verdict() on the live readers, with stand-in 'loginctl' and 'systemctl' programs
    (tests/gamescope_standins.py) answering from session facts recorded in a SteamOS guest,
    each case naming its file, and from derived cases: the moment between two sessions, a
    stale manager environment, the unit names of ChimeraOS, Bazzite and Nobara, a session
    started from a TTY. Game Mode is 'gamescope' in every recorded state (unit activating,
    deactivating, failed in the crash loop).
  - Machines without any gamescope session (KDE, GNOME, an X11 Xfce session, a TTY-started
    window manager, no 'loginctl' at all, 'loginctl' timing out or printing garbage): always
    'desktop'.
  - A gamescope window inside a desktop session (with gamescope sessions installed, a
    leftover failed Game Mode unit, a 'gamescope' process): 'desktop'. No process is looked
    at: stand-in 'pgrep' and 'ps' programs log any call, and none is made.
  - The readers on timeouts (killed in time), missing tools and malformed answers: "not
    known", never an exception. A command that writes without end is stopped at the output
    limit, long before its time limit.
  - The data folders: the standard ones always, then the first entries of XDG_DATA_DIRS.
  - start_allowed() and the command line's exit status (0, 80, 1, 2) and line.
  - env_context: XDG_CURRENT_DESKTOP 'gamescope' gives DESKTOP_ENV and WINDOW_MGR 'gamescope'
    (no process needed); a 'gamescope' process in a KDE session never becomes the window
    manager; is_gamescope_env().
  - The guard of both default configs (run as in tests/test_unsupported_environment.py): a
    gamescope desktop or window manager exits with 78 before 'environ_api', in any session
    type; other pairs are as before. Run through the vendored keymapper's own config loading,
    the guard's 78 reaches the keymapper's exit status without a traceback (where 75 became 1).
  - The installer's text for a config service that ended with 78 names a gamescope session.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261222'

import os
import sys
import time
import types
import shutil
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR, TESTS_DIR     # noqa: E402

if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gamescope_standins as standins                    # noqa: E402
import test_unsupported_environment as unsupported_cases  # noqa: E402

from toshy_common import env_context                     # noqa: E402
from toshy_common import gamescope_session as gsess      # noqa: E402

GAME, DESKTOP, UNDETERMINED = 'gamescope', 'desktop', 'undetermined'
LOGGED_TOOLS = ('pgrep', 'ps')


class _Scratch:
    """A scratch folder with stand-ins in 'bin' (and logging 'pgrep'/'ps'), an empty or
    filled 'share' for XDG_DATA_DIRS, and os.environ pointed at them while in use."""

    def __init__(self, world, session_files=None, with_tools=True):
        self.root = tempfile.mkdtemp(prefix='toshy-gamescope-')
        self.bin_dir = os.path.join(self.root, 'bin')
        self.share_dir = os.path.join(self.root, 'share')
        os.makedirs(self.bin_dir)
        os.makedirs(self.share_dir)
        if with_tools:
            standins.write_standins(self.bin_dir, world)
        for tool_name in LOGGED_TOOLS:
            tool_path = os.path.join(self.bin_dir, tool_name)
            with open(tool_path, 'w', encoding='utf-8') as tool_file:
                tool_file.write(f'#!/bin/sh\necho "$0 $*" >> "{self.root}/process-tools.log"\n')
            os.chmod(tool_path, 0o755)
        standins.write_session_files(self.share_dir, session_files or {})
        self.env_patch = standins.EnvPatch(PATH=self.bin_dir, XDG_DATA_DIRS=self.share_dir)

    def __enter__(self):
        self.env_patch.__enter__()
        return self

    def __exit__(self, *exc_info):
        self.env_patch.__exit__(*exc_info)
        shutil.rmtree(self.root, ignore_errors=True)
        return False

    def process_tool_calls(self):
        log_path = os.path.join(self.root, 'process-tools.log')
        return open(log_path, encoding='utf-8').read() if os.path.exists(log_path) else ''


def _verdict(world, env_name='', session_files=None, with_tools=True):
    """session_verdict() with the stand-ins answering from 'world'."""
    with _Scratch(world, session_files, with_tools) as scratch:
        verdict, reason, session_id = gsess.session_verdict(env_name)
        assert scratch.process_tool_calls() == '', scratch.process_tool_calls()
    return verdict, reason, session_id


# Recorded in the SteamOS guest (the file named in each line).
GUEST_CASES = [
    # (label, world, expected verdict)
    ('mode-1-boot.txt: boot into Game Mode, unit deactivating in the crash loop',
     standins.guest_world('30', 'gamescope', [['gamescope-session.service', 'deactivating'],
                                              ['gamescope-session.target', 'inactive']],
                          standins.GAME_ENV), GAME),
    ('mode-2-gamemode-crashloop.txt: Game Mode units failed',
     standins.guest_world('23', 'gamescope', [['gamescope-session.service', 'failed']],
                          standins.GAME_ENV), GAME),
    ('mode-3-desktop.txt: Desktop Mode, Plasma Wayland',
     standins.guest_world('27', 'KDE', [], standins.PLASMA_ENV), DESKTOP),
    ('switch-2-gamemode-12s.txt: 12 s after a switch to Game Mode, unit activating',
     standins.guest_world('84', 'gamescope', [['gamescope-session.service', 'activating'],
                                              ['gamescope-session.target', 'inactive']],
                          standins.GAME_ENV), GAME),
    ('switch-3-gamemode-45s.txt: 45 s into Game Mode, unit deactivating again',
     standins.guest_world('90', 'gamescope', [['gamescope-session.service', 'deactivating']],
                          standins.GAME_ENV), GAME),
    ('switch-5-back-to-desktop-45s.txt: back in Desktop Mode, a failed Game Mode unit left',
     standins.guest_world('118', 'KDE', [['gamescope-session.service', 'failed']],
                          standins.PLASMA_ENV), DESKTOP),
    ('reboot-into-gamemode.txt: after a reboot into Game Mode',
     standins.guest_world('9', 'gamescope', [['gamescope-session.service', 'activating']],
                          standins.GAME_ENV), GAME),
    ('reboot-then-desktop.txt: then Desktop Mode, the manager environment still Game Mode',
     standins.guest_world('14', 'KDE', [], standins.GAME_ENV), DESKTOP),
]


def test_names_gamescope():
    """Names as the display managers and session files give them, and odd values."""
    yes_names = ['gamescope', 'Gamescope', ' GAMESCOPE ', 'gamescope-session-steam',
                 'gamescope-session-steam-plus', 'gamescope_session', 'KDE:gamescope',
                 'gamescope-wayland.desktop', '/usr/share/wayland-sessions/gamescope-wayland',
                 'gamescope;', 'x,gamescope-session-ogui-steam']
    no_names = ['KDE', 'plasma', 'gamescopeish', 'notgamescope', 'my-gamescope', '', ' ', None,
                42, b'gamescope', ['gamescope'], 'gamescope' * 40, 'GNOME:ubuntu', 'sway']
    for name in yes_names:
        assert gsess.names_gamescope(name) is True, name
    for name in no_names:
        assert gsess.names_gamescope(name) is False, name
    env_cases = [
        ({'XDG_CURRENT_DESKTOP': 'KDE', 'XDG_SESSION_DESKTOP': 'gamescope'}, 'KDE'),
        ({'XDG_CURRENT_DESKTOP': '  ', 'XDG_SESSION_DESKTOP': 'gamescope'}, 'gamescope'),
        ({'DESKTOP_SESSION': 'gamescope-wayland'}, 'gamescope-wayland'),
        ({'XDG_CURRENT_DESKTOP': 7, 'DESKTOP_SESSION': 'plasma'}, 'plasma'),
        ({}, ''),
        (None, ''),
    ]
    for environ, expected in env_cases:
        assert gsess.env_desktop_name(environ) == expected, (environ, expected)
    return True


def test_guest_sessions():
    """Every recorded Game Mode state is 'gamescope', every Desktop Mode state 'desktop'."""
    for label, world, expected in GUEST_CASES:
        verdict, reason, session_id = _verdict(world, '', standins.STEAMOS_SESSION_FILES)
        assert verdict == expected, (label, verdict, reason)
        assert session_id == world['display'], (label, session_id)
        assert f"session '{world['display']}'" in reason, (label, reason)
    return True


def test_other_distros_and_moments():
    """Unit and session names of other gamescope sessions, and the moments between two
    sessions or with logind unreadable on a system with gamescope sessions."""
    plus_unit = 'gamescope-session-plus@steam.service'
    tty_world = standins.guest_world('5', '', [[plus_unit, 'active']], standins.GAME_ENV,
                                     session_type='tty')
    cases = [
        ('LightDM/GDM name the session file (ChimeraOS, Nobara)',
         standins.guest_world('7', 'gamescope-session-steam', [[plus_unit, 'active']],
                              standins.GAME_ENV), '', GAME),
        ('Bazzite: SDDM, gamescope-session-plus@ogui-steam starting, its target unused',
         standins.guest_world('12', 'gamescope', [
             ['gamescope-session-plus@ogui-steam.service', 'activating'],
             ['gamescope-session.target', 'inactive']], standins.GAME_ENV), '', GAME),
        ('Game Mode started from a TTY: no Desktop, the unit runs', tty_world, '', GAME),
        ('between sessions: no display session, the old unit deactivating',
         standins.guest_world('', '', [['gamescope-session.service', 'deactivating']],
                              standins.GAME_ENV), 'gamescope', GAME),
        ('between sessions: no display session, the manager environment names gamescope',
         standins.guest_world('', '', [['gamescope-session.service', 'inactive']],
                              standins.GAME_ENV), 'gamescope', UNDETERMINED),
        ('between sessions: no display session, environment Plasma, sessions installed',
         standins.guest_world('', '', [], standins.PLASMA_ENV), 'KDE', UNDETERMINED),
        ('display session closing',
         dict(standins.guest_world('44', 'KDE', [], standins.PLASMA_ENV), sessions={
             '44': standins.seat_session('KDE', state='closing')}), 'KDE', UNDETERMINED),
    ]
    for label, world, env_name, expected in cases:
        verdict, reason, _ = _verdict(world, env_name, standins.STEAMOS_SESSION_FILES)
        assert verdict == expected, (label, verdict, reason)
    return True


def _ordinary_world(display, desktop, session_type, env):
    return {'display': display, 'sessions': {display: standins.seat_session(desktop,
                                                                           session_type)},
            'units': [], 'env': env, 'unit_files': []}


ORDINARY_FILES = {
    'wayland-sessions/plasmawayland.desktop': '[Desktop Entry]\nDesktopNames=KDE\n',
    'wayland-sessions/gnome.desktop': '[Desktop Entry]\nDesktopNames=GNOME\n',
    'xsessions/xfce.desktop': '[Desktop Entry]\nDesktopNames=XFCE\n',
    'xsessions/i3.desktop': '[Desktop Entry]\nExec=i3\n',
}


def test_ordinary_machines_say_desktop():
    """No trace of a gamescope session: 'desktop' whatever logind does."""
    cases = [
        ('KDE Wayland', _ordinary_world('3', 'KDE', 'wayland', {'XDG_CURRENT_DESKTOP': 'KDE'}),
         'KDE'),
        ('GNOME under GDM', _ordinary_world('2', 'gnome', 'wayland',
                                            {'XDG_CURRENT_DESKTOP': 'GNOME'}), 'GNOME'),
        ('Xfce on X11', _ordinary_world('c1', 'xfce', 'x11', {}), 'XFCE'),
        ('i3 from a TTY with startx', _ordinary_world('4', '', 'tty', {}), 'i3'),
        ('a TTY session and no environment', _ordinary_world('6', '', 'tty', {}), ''),
        ('no display session', dict(_ordinary_world('3', 'KDE', 'wayland', {}), display=''),
         'KDE'),
        ('loginctl fails', dict(_ordinary_world('3', 'KDE', 'wayland', {}),
                                broken={'show-user': 'fail', 'units': 'fail'}), 'KDE'),
        ('show-session prints garbage', dict(_ordinary_world('3', 'KDE', 'wayland', {}),
                                             broken={'show-session': 'Id=3\nDesktop=KDE\n'
                                                     'Bogus line\n'}), 'Sway'),
        ('show-user prints two ids', dict(_ordinary_world('3', 'KDE', 'wayland', {}),
                                          broken={'show-user': '3\n9\n'}), ''),
        ('show-session answers for another id', dict(_ordinary_world('3', 'KDE', 'wayland', {}),
                                                     broken={'show-session': 'Id=8\n'}), ''),
    ]
    for label, world, env_name in cases:
        verdict, reason, _ = _verdict(world, env_name, ORDINARY_FILES)
        assert verdict == DESKTOP, (label, verdict, reason)
    verdict, reason, _ = _verdict({}, 'KDE', ORDINARY_FILES, with_tools=False)
    assert verdict == DESKTOP and 'could not be asked' in reason, (verdict, reason)
    return True


def test_nested_gamescope_is_desktop():
    """A gamescope window inside Plasma: the session keeps its desktop's name, so the
    verdict is 'desktop' also on a system with gamescope sessions installed, a failed Game
    Mode unit left over and the manager environment of an earlier Game Mode visit; no
    process tool is run (checked in _verdict)."""
    worlds = [
        standins.guest_world('27', 'KDE', [], standins.PLASMA_ENV),
        standins.guest_world('27', 'KDE', [['gamescope-session-plus@steam.service', 'failed']],
                             standins.PLASMA_ENV),
        standins.guest_world('31', 'KDE', [['gamescope-session.service', 'inactive']],
                             dict(standins.PLASMA_ENV, XDG_SESSION_DESKTOP='gamescope')),
    ]
    for world in worlds:
        verdict, reason, _ = _verdict(world, 'KDE', standins.STEAMOS_SESSION_FILES)
        assert verdict == DESKTOP, (world, verdict, reason)
    # The same with a gamescope process: the detection never reads processes, so a fake
    # '/proc' is not needed to show it: the stand-in 'pgrep' and 'ps' stay unused.
    return True


def test_readers_on_timeouts_and_garbage():
    """Each reader gives "not known" on a tool that sleeps (killed after the time limit), a
    missing tool, a failing one, and answers in the wrong shape."""
    saved_timeout = gsess.CMD_TIMEOUT_SECS
    gsess.CMD_TIMEOUT_SECS = 1
    try:
        sleepy = standins.guest_world('30', 'gamescope', [], standins.GAME_ENV)
        sleepy['broken'] = {'show-user': 'sleep', 'units': 'sleep', 'list-unit-files': 'sleep',
                            'show-environment': 'sleep', 'show-session-desktop': 'sleep'}
        with _Scratch(sleepy, standins.STEAMOS_SESSION_FILES):
            started = time.monotonic()
            assert gsess.read_display_session() is None
            assert gsess.read_running_units() is None
            assert gsess.unit_file_traces() is None
            assert gsess.read_session_desktop('30') is None
            elapsed = time.monotonic() - started
            assert elapsed < 10, elapsed
            # Units unknown, the environment says Game Mode: undetermined, never 'desktop'.
            verdict, _, _ = gsess.session_verdict('gamescope')
            assert verdict == UNDETERMINED, verdict
            # Only the session files are left to show the system has gamescope sessions.
            verdict, _, _ = gsess.session_verdict('')
            assert verdict == UNDETERMINED, verdict
    finally:
        gsess.CMD_TIMEOUT_SECS = saved_timeout
    garbage_units = [
        'Id=gamescope-session.service\nActiveState=active\nExtra=1\n',
        'Id=other.service\nActiveState=active\n',
        'Id=gamescope-session.service\n',
        'ActiveState=active\n\nId=gamescope-session.service\nActiveState=active\n',
        'Id=gamescope-session.service\nActiveState=act\x1bive\n',
    ]
    for unit_text in garbage_units:
        world = standins.guest_world('30', 'gamescope', [], standins.GAME_ENV)
        world['broken'] = {'units': unit_text}
        with _Scratch(world):
            assert gsess.read_running_units() is None, unit_text
    big_world = standins.guest_world('30', 'gamescope', [], standins.GAME_ENV)
    big_world['broken'] = {'show-session': 'Id=30\n' + 'Desktop=' + 'k' * 300 + '\n'}
    with _Scratch(big_world):
        assert gsess.read_display_session() is None
    huge_world = standins.guest_world('30', 'gamescope', [], standins.GAME_ENV)
    huge_world['broken'] = {'show-session-desktop': 'Id=30\nDesktop=KDE\n' * 5000}
    with _Scratch(huge_world):
        assert gsess.read_session_desktop('30') is None
    for odd_answer, expected in (('Id=30\nDesktop=\n', ''), ('Id=31\nDesktop=KDE\n', None),
                                 ('Desktop=gamescope\n', None),
                                 ('Id=30\nDesktop=gamescope\nDesktop=KDE\n', None)):
        odd_world = standins.guest_world('30', 'gamescope', [], standins.GAME_ENV)
        odd_world['broken'] = {'show-session-desktop': odd_answer}
        with _Scratch(odd_world):
            assert gsess.read_session_desktop('30') == expected, odd_answer
    for bad_id in ('', '3 0', '../30', 'x' * 65, None):
        assert gsess.read_session_desktop(bad_id) is None, bad_id
    # Output without end ('yes'): stopped at the limit, not at the time limit, and only up to
    # the limit held. A command that stays silent past its time limit is killed.
    yes_path = shutil.which('yes', path='/usr/bin:/bin')
    sleep_path = shutil.which('sleep', path='/usr/bin:/bin')
    assert yes_path and sleep_path
    started = time.monotonic()
    assert gsess.run_command([yes_path, 'Desktop=gamescope'], timeout=20) is None
    assert time.monotonic() - started < 5, time.monotonic() - started
    started = time.monotonic()
    assert gsess.run_command([sleep_path, '30'], timeout=1) is None
    assert time.monotonic() - started < 5, time.monotonic() - started
    exact = 'k' * gsess.OUTPUT_LIMIT
    assert gsess.run_command(['/bin/sh', '-c', f'printf %s {exact}']) == exact
    assert gsess.run_command(['/bin/sh', '-c', f'printf %s {exact}x']) is None
    assert gsess.run_command(['/bin/sh', '-c', 'echo Id=7; exit 3']) is None
    assert gsess.run_command(['/nonexistent/toshy-missing-tool']) is None
    return True


def test_session_file_traces():
    """Session files named for gamescope or with it in DesktopNames count; others, a folder
    that cannot be read and relative XDG_DATA_DIRS entries do not."""
    scratch_root = tempfile.mkdtemp(prefix='toshy-gamescope-files-')
    try:
        named = os.path.join(scratch_root, 'named')
        listed = os.path.join(scratch_root, 'listed')
        plain = os.path.join(scratch_root, 'plain')
        standins.write_session_files(named, {'wayland-sessions/gamescope-session-steam.desktop':
                                             '[Desktop Entry]\nName=Steam\n'})
        standins.write_session_files(listed, {'xsessions/steam-big-picture.desktop':
                                              '[Desktop Entry]\nDesktopNames = gamescope;\n'})
        standins.write_session_files(plain, ORDINARY_FILES)
        assert gsess.session_file_traces({'XDG_DATA_DIRS': named}) is True
        assert gsess.session_file_traces({'XDG_DATA_DIRS': f'{plain}:{listed}'}) is True
        assert gsess.session_file_traces({'XDG_DATA_DIRS': plain}) is False
        assert gsess.session_file_traces({'XDG_DATA_DIRS': 'relative/dir:' + plain}) is False
        assert gsess.session_file_traces({'XDG_DATA_DIRS': os.path.join(scratch_root,
                                                                        'missing')}) is False
        assert gsess.session_data_dirs({}) == ['/usr/local/share', '/usr/share']
        long_dirs = [f'/opt/data{index}' for index in range(40)]
        long_text = ':'.join(['relative', '/usr/share/'] + long_dirs[:5] + ['/opt/data2']
                             + long_dirs[5:])
        assert gsess.session_data_dirs({'XDG_DATA_DIRS': long_text}) == \
            ['/usr/local/share', '/usr/share'] + long_dirs[:gsess.SESSION_DIRS_LIMIT]
        assert gsess.session_data_dirs({'XDG_DATA_DIRS': None}) == ['/usr/local/share',
                                                                     '/usr/share']
    finally:
        shutil.rmtree(scratch_root, ignore_errors=True)
    return True


def test_start_allowed():
    cases = [
        ((GAME, 'KDE'), False),
        ((UNDETERMINED, 'KDE'), False),
        ((DESKTOP, 'gamescope'), False),
        ((DESKTOP, 'KDE:gamescope'), False),
        ((DESKTOP, 'KDE'), True),
        ((DESKTOP, ''), True),
        (('something else', 'KDE'), False),
    ]
    for (verdict, env_name), expected in cases:
        allowed, why_not = gsess.start_allowed(verdict, env_name)
        assert allowed is expected, (verdict, env_name)
        assert bool(why_not) is not expected, (verdict, env_name, why_not)
    return True


def _run_cli(scratch, args, extra_env=None):
    child_env = {'PATH': scratch.bin_dir, 'XDG_DATA_DIRS': scratch.share_dir,
                 'PYTHONPATH': SHIPPED_DIR, 'PYTHONDONTWRITEBYTECODE': '1', 'HOME': scratch.root}
    child_env.update(extra_env or {})
    proc = subprocess.run([sys.executable, '-m', 'toshy_common.gamescope_session'] + args,
                          cwd='/', env=child_env, capture_output=True, text=True, timeout=60)
    return proc.returncode, proc.stdout


def test_command_line():
    """Exit status and line of the commands the scripts use."""
    game = standins.guest_world('84', 'gamescope', [['gamescope-session.service', 'activating']],
                                standins.GAME_ENV)
    stale = standins.guest_world('118', 'KDE', [], standins.GAME_ENV)
    plain = _ordinary_world('3', 'KDE', 'wayland', {'XDG_CURRENT_DESKTOP': 'KDE'})
    with _Scratch(game, standins.STEAMOS_SESSION_FILES) as scratch:
        status, line = _run_cli(scratch, ['check-start'], {'XDG_CURRENT_DESKTOP': 'gamescope'})
        assert status == 80 and "session '84' is a gamescope session" in line, (status, line)
        assert 'Toshy starts at the next login to a desktop session' in line, line
        status, line = _run_cli(scratch, ['session-desktop', '84'])
        assert status == 0 and "(desktop 'gamescope')" in line, (status, line)
        status, line = _run_cli(scratch, ['session-desktop', '31'])
        assert status == 1 and "(desktop '')" in line, (status, line)
        status, line = _run_cli(scratch, ['session-desktop', '77'])
        assert status == 2 and "session '77'" in line, (status, line)
    with _Scratch(stale, standins.STEAMOS_SESSION_FILES) as scratch:
        status, line = _run_cli(scratch, ['check-start'], {'XDG_CURRENT_DESKTOP': 'gamescope'})
        assert status == 80 and "still names desktop 'gamescope'" in line, (status, line)
        status, line = _run_cli(scratch, ['check-start'], {'XDG_CURRENT_DESKTOP': 'KDE'})
        assert status == 0 and "session '118' is a desktop session" in line, (status, line)
        status, line = _run_cli(scratch, ['session-desktop', '118'])
        assert status == 1 and "(desktop 'KDE')" in line, (status, line)
    with _Scratch(plain, ORDINARY_FILES) as scratch:
        assert _run_cli(scratch, ['check-start'], {'XDG_CURRENT_DESKTOP': 'KDE'})[0] == 0
        for odd_args in (['no-such-command'], [], ['check-start', 'extra'],
                         ['session-desktop'], ['session-desktop', '3', '4']):
            status, line = _run_cli(scratch, odd_args)
            assert status == 2 and 'unknown command' in line, (odd_args, status, line)
    return True


def test_env_context_names_gamescope():
    """DESKTOP_ENV and WINDOW_MGR 'gamescope' from the Game Mode environment, without a
    process; a gamescope process in a KDE session is never the window manager."""
    env_info = env_context.EnvironmentInfo.__new__(env_context.EnvironmentInfo)
    env_info.DESKTOP_ENV = None
    env_info.WINDOW_MGR = None
    env_info.is_process_running = lambda name: (_ for _ in ()).throw(
        AssertionError(f'process check for {name!r} in a gamescope session'))
    with standins.EnvPatch(XDG_CURRENT_DESKTOP='gamescope', XDG_SESSION_DESKTOP='gamescope',
                           DESKTOP_SESSION='gamescope-wayland', XDG_SESSION_TYPE='x11'):
        env_info._get_desktop_environment()
        env_info._get_window_manager()
    assert (env_info.DESKTOP_ENV, env_info.WINDOW_MGR) == ('gamescope', 'gamescope')
    # LightDM/GDM: only DESKTOP_SESSION names the session file.
    env_info.DESKTOP_ENV = None
    with standins.EnvPatch(XDG_CURRENT_DESKTOP=None, XDG_SESSION_DESKTOP=None,
                           DESKTOP_SESSION='gamescope-session-steam'):
        env_info._get_desktop_environment()
    assert env_info.DESKTOP_ENV == 'gamescope', env_info.DESKTOP_ENV
    # A KDE session where only 'gamescope' (a game's window) runs of the known names.
    for desktop_env in ('kde', 'unknownde', 'lxqt'):
        nested_info = env_context.EnvironmentInfo.__new__(env_context.EnvironmentInfo)
        nested_info.DESKTOP_ENV = desktop_env
        nested_info.WINDOW_MGR = None
        nested_info.is_process_running = lambda name: name == 'gamescope'
        nested_info.get_lxqt_window_manager = lambda: None
        nested_info._get_window_manager()
        assert nested_info.WINDOW_MGR == 'wm_unidentified_by_logic', (desktop_env,
                                                                     nested_info.WINDOW_MGR)
    assert env_context.is_gamescope_env('gamescope', 'gamescope') is True
    assert env_context.is_gamescope_env('kde', ' GameScope ') is True
    assert env_context.is_gamescope_env('Gamescope', None) is True
    for desktop_env, window_mgr in (('kde', 'kwin_wayland'), (None, None), (42, b'gamescope'),
                                    ('gamescope-session', 'labwc'), ('', '')):
        assert env_context.is_gamescope_env(desktop_env, window_mgr) is False, (desktop_env,
                                                                                window_mgr)
    return True


def test_config_guard_stops_in_gamescope():
    """Both configs: a gamescope desktop or window manager exits 78 before 'environ_api', in
    an x11, wayland or unknown session; the error names the detected values."""
    cases = [
        ('x11', 'gamescope', 'gamescope'),
        ('X11', 'gamescope', 'wm_unidentified_by_logic'),
        ('wayland', 'gamescope', 'gamescope'),
        ('none_detected', 'none_detected', 'Gamescope'),
        ('x11', ' GameScope', None),
    ]
    for config_name in unsupported_cases.CONFIG_FILES:
        for session_type, desktop_env, window_mgr in cases:
            label = (config_name, session_type, desktop_env, window_mgr)
            exit_code, environ_calls, error_lines = unsupported_cases._run_config_section(
                config_name, session_type, desktop_env, window_mgr)
            assert exit_code == 78, (exit_code, label)
            assert environ_calls == [], (environ_calls, label)
            assert len(error_lines) == 1 and "gamescope session ('Game Mode')" in \
                error_lines[0], (error_lines, label)
            assert f"DESKTOP_ENV = '{desktop_env}'" in error_lines[0], (error_lines, label)
        # Not gamescope: as before (an x11 pair reaches 'environ_api').
        exit_code, environ_calls, _ = unsupported_cases._run_config_section(
            config_name, 'x11', 'kde', 'kwin_x11')
        assert exit_code is None and environ_calls == [{'session_type': 'x11',
                                                        'wl_compositor': 'kwin_x11'}]
    return True


KEYMAPPER_SRC = os.path.join(REPO_DIR, 'vendors', 'xwaykeyz-main', 'src')

# Loads a config through the vendored keymapper's own 'main()' and exits with the keymapper's
# status. The keymapper must never reach this machine's keyboards (an earlier draft of this
# test let it start device autodetection on the real machine for a moment), so before any
# keymapper module is imported, every way to devices is replaced by a stand-in that records
# the call in DEVICE_LOG and raises:
#   evdev.list_devices, evdev.util.list_devices           listing /dev/input
#   evdev.InputDevice, evdev.device.InputDevice           opening an input device
#   evdev.UInput, evdev.uinput.UInput                     creating the virtual output device
#   xwaykeyz.input (the whole module, in sys.modules)     the event loop with device grabs
#   xwaykeyz.devices.check_input_permissions             a look at /dev/input
#   cli.uinput_device_exists, cli.has_access_to_uinput    answer yes without opening uinput
# The real list_devices also gets an empty scratch folder as its default, should anything
# reach it anyway. A config that loads ends the process with CONFIG_LOADED_STATUS right after
# loading. The subprocess has a hard timeout; the test asserts DEVICE_LOG stays empty.
CONFIG_LOADED_STATUS = 99
KEYMAPPER_RUNNER = """
import os
import sys
import types

device_log, empty_dir, config_path = sys.argv[1:4]

def refuse(name):
    def stand_in(*args, **kwargs):
        with open(device_log, 'a') as log_file:
            log_file.write(name + '\\n')
        raise RuntimeError('test fence: ' + name + ' must not be reached')
    return stand_in

import evdev
import evdev.util
import evdev.device
import evdev.uinput
evdev.util.list_devices.__defaults__ = (empty_dir,) + evdev.util.list_devices.__defaults__[1:]
evdev.list_devices = evdev.util.list_devices = refuse('list_devices')
evdev.InputDevice = evdev.device.InputDevice = refuse('InputDevice')
evdev.UInput = evdev.uinput.UInput = refuse('UInput')
input_stand_in = types.ModuleType('xwaykeyz.input')
input_stand_in.main_loop = refuse('main_loop')
sys.modules['xwaykeyz.input'] = input_stand_in

import xwaykeyz.devices
xwaykeyz.devices.check_input_permissions = refuse('check_input_permissions')
import xwaykeyz.cli as cli
cli.uinput_device_exists = lambda: True
cli.has_access_to_uinput = lambda: True
original_eval_config = cli.eval_config
def eval_config_then_stop(path):
    original_eval_config(path)
    print('config loaded', flush=True)
    os._exit(%d)
cli.eval_config = eval_config_then_stop
sys.argv = ['xwaykeyz', '-w', '-c', config_path]
cli.main()
os._exit(98)
""" % CONFIG_LOADED_STATUS


def _guard_text(config_name, status_text=None):
    """The gamescope guard block of a default config, with its status replaced by
    'status_text' when given."""
    with open(os.path.join(SHIPPED_DIR, 'default-toshy-config', config_name),
              encoding='utf-8') as config_file:
        config_text = config_file.read()
    start = config_text.index('# A gamescope session ("Game Mode"')
    end_line = '    sys.exit(GAMESCOPE_REFUSAL_STATUS)\n'
    block = config_text[start:config_text.index(end_line) + len(end_line)]
    if status_text is not None:
        block = block.replace('sys.exit(GAMESCOPE_REFUSAL_STATUS)', f'sys.exit({status_text})')
    return block


def _run_through_keymapper(scratch_dir, guard_block, desktop_env, window_mgr):
    config_path = os.path.join(scratch_dir, 'guard_config.py')
    with open(config_path, 'w', encoding='utf-8') as config_file:
        config_file.write('import sys\nfrom xwaykeyz.lib.logger import error\n'
                          f"SESSION_TYPE = 'x11'\nDESKTOP_ENV = {desktop_env!r}\n"
                          f'WINDOW_MGR = {window_mgr!r}\n' + guard_block)
    runner_path = os.path.join(scratch_dir, 'run_keymapper.py')
    with open(runner_path, 'w', encoding='utf-8') as runner_file:
        runner_file.write(KEYMAPPER_RUNNER)
    device_log = os.path.join(scratch_dir, 'device-calls.log')
    empty_dir = os.path.join(scratch_dir, 'no-devices')
    os.makedirs(empty_dir, exist_ok=True)
    child_env = {'PATH': '/usr/bin:/bin', 'HOME': scratch_dir, 'PYTHONDONTWRITEBYTECODE': '1',
                 'PYTHONPATH': f'{KEYMAPPER_SRC}:{SHIPPED_DIR}'}
    proc = subprocess.run([sys.executable, runner_path, device_log, empty_dir, config_path],
                          cwd=scratch_dir, env=child_env, capture_output=True, text=True,
                          timeout=30)
    assert not os.path.exists(device_log), open(device_log, encoding='utf-8').read()
    return proc.returncode, proc.stdout + proc.stderr


def test_guard_status_reaches_the_keymapper_exit():
    """The guard of both configs, loaded by the vendored keymapper: its status 78 is the
    keymapper's exit status, with the guard's message and no traceback. The same block with
    75 (the earlier status) ends as 1 with a traceback, the case this test is here to catch.
    Not gamescope: the config loads (the run stops there, before any input device)."""
    if not os.path.isdir(KEYMAPPER_SRC):
        print('NOTE: no vendored keymapper in this checkout; not checked')
        return True
    scratch_dir = tempfile.mkdtemp(prefix='toshy-gamescope-keymapper-')
    try:
        for config_name in unsupported_cases.CONFIG_FILES:
            for desktop_env, window_mgr in (('gamescope', 'gamescope'),
                                            ('kde', 'Gamescope')):
                status, output = _run_through_keymapper(scratch_dir, _guard_text(config_name),
                                                        desktop_env, window_mgr)
                label = (config_name, desktop_env, window_mgr)
                assert status == 78, (label, status, output)
                assert "gamescope session ('Game Mode')" in output, (label, output)
                assert 'Traceback' not in output, (label, output)
            status, output = _run_through_keymapper(scratch_dir, _guard_text(config_name, '75'),
                                                    'gamescope', 'gamescope')
            assert status == 1 and 'Traceback' in output, (config_name, status, output)
            status, output = _run_through_keymapper(scratch_dir, _guard_text(config_name),
                                                    'gnome', 'gnome-shell')
            assert status == CONFIG_LOADED_STATUS and 'config loaded' in output, \
                (config_name, status, output)
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)
    return True


def test_installer_text_for_a_gamescope_refusal():
    """The installer's text for a config service that ended with 78: in a gamescope session it
    says so (no advice about 'wlroots_compositors'); elsewhere it is as before."""
    installer = unsupported_cases.installer
    saved_env_ctx = installer.env_ctx
    had_cnfg = hasattr(installer, 'cnfg')
    saved_cnfg = getattr(installer, 'cnfg', None)
    if not had_cnfg:
        installer.cnfg = types.SimpleNamespace(toshy_dir_path='/nonexistent/toshy-config')
    try:
        for desktop_env, window_mgr in (('gamescope', 'gamescope'), ('kde', 'Gamescope')):
            installer.env_ctx = saved_env_ctx.replace(SESSION_TYPE='x11', DESKTOP_ENV=desktop_env,
                                                      WINDOW_MGR=window_mgr)
            text = installer.unsupported_env_text()
            assert "gamescope session ('Game Mode')" in text, text
            assert 'wlroots_compositors' not in text, text
        installer.env_ctx = saved_env_ctx.replace(SESSION_TYPE='wayland', DESKTOP_ENV='xfce',
                                                  WINDOW_MGR='niri')
        text = installer.unsupported_env_text()
        assert "window manager 'niri'" in text and 'Game Mode' not in text, text
    finally:
        installer.env_ctx = saved_env_ctx
        if had_cnfg:
            installer.cnfg = saved_cnfg
        else:
            del installer.cnfg
    return True


def main() -> int:
    test_fns = [
        test_names_gamescope,
        test_guest_sessions,
        test_other_distros_and_moments,
        test_ordinary_machines_say_desktop,
        test_nested_gamescope_is_desktop,
        test_readers_on_timeouts_and_garbage,
        test_session_file_traces,
        test_start_allowed,
        test_command_line,
        test_env_context_names_gamescope,
        test_config_guard_stops_in_gamescope,
        test_guard_status_reaches_the_keymapper_exit,
        test_installer_text_for_a_gamescope_refusal,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err}')
            results_lst.append(False)
        except KeyboardInterrupt:
            raise
        except SystemExit as exit_err:
            print(f'FAIL {test_fn.__name__}: ended in SystemExit with exit code {exit_err.code!r}')
            results_lst.append(False)
        except BaseException as test_exc:
            print(f'FAIL {test_fn.__name__}: raised {type(test_exc).__name__}: {test_exc}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'{passed_cnt}/{len(results_lst)} tests passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
