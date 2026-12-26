#!/usr/bin/env python3
"""
tests/test_wlroots_compositor_names.py

Detection of the compositors that were added from their source (cwc, driftwm, kylin-wlcom,
mango, phoc, pinnacle, scroll, somewm), in a made-up session ('SessionWorld'):

  - each is found under its desktop name, and without any desktop name;
  - a process with one of these names does not displace a compositor that was known before,
    whether or not the desktop is known;
  - 'treeland', which runs as another user, is taken from the session's name, in DDE only.
"""
__version__ = '20261225'

import io
import os
import sys
import contextlib

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from tests.companion_gate_standins import SessionWorld
from toshy_common.env_context import detect_environment


def _detected(desktop_vars, processes):
    """(DESKTOP_ENV, WINDOW_MGR) in a Wayland session with these variables and processes."""
    env = dict(desktop_vars, XDG_SESSION_TYPE='wayland', WAYLAND_DISPLAY='wayland-0')
    with SessionWorld(env=env, processes=processes, wayland_sockets=('wayland-0',)), \
            contextlib.redirect_stdout(io.StringIO()):
        env_ctx = detect_environment()
    return env_ctx.DESKTOP_ENV, env_ctx.WINDOW_MGR


def test_found_under_the_desktop_name_and_without_one():
    cases = [
        ('cwc', 'cwc', 'cwc'),
        ('driftwm', 'driftwm', 'driftwm'),
        ('UKUI', 'ukui', 'kylin-wlcom'),
        ('mango:wlroots', 'mango', 'mango'),
        ('Phosh:GNOME', 'phosh', 'phoc'),
        ('GNOME:Phosh', 'gnome', 'phoc'),
        ('pinnacle', 'pinnacle', 'pinnacle'),
        ('scroll:wlroots', 'scroll', 'scroll'),
        ('somewm', 'somewm', 'somewm'),
    ]
    for desktop_var, desktop_env, compositor in cases:
        processes = ('dbus-daemon', compositor, 'foot')
        found = _detected({'XDG_CURRENT_DESKTOP': desktop_var}, processes)
        assert found == (desktop_env, compositor), (desktop_var, found)
        found = _detected({}, processes)
        assert found == ('none_detected', compositor), (compositor, found)


def test_known_compositors_win_over_the_new_names():
    cases = [
        ({'XDG_CURRENT_DESKTOP': 'KDE', 'KDE_SESSION_VERSION': '6'},
            ('scroll', 'kwin_wayland', 'mango'), ('kde', 'kwin_wayland')),
        ({'XDG_CURRENT_DESKTOP': 'Obscure'}, ('mango', 'pinnacle', 'xfwl4'), ('obscure', 'xfwl4')),
        ({}, ('cwc', 'scroll', 'xfwl4'), ('none_detected', 'xfwl4')),
    ]
    for desktop_vars, processes, expected in cases:
        found = _detected(desktop_vars, processes)
        assert found == expected, (desktop_vars, processes, found)


def test_treeland_from_the_session_name():
    cases = [
        ({'XDG_CURRENT_DESKTOP': 'DDE', 'XDG_SESSION_DESKTOP': 'Treeland'}, ('dde', 'treeland')),
        ({'XDG_CURRENT_DESKTOP': 'Treeland'}, ('dde', 'treeland')),
        ({'XDG_CURRENT_DESKTOP': 'DDE', 'XDG_SESSION_DESKTOP': 'deepin'}, ('dde', 'deepin-kwin_x11')),
        ({'XDG_CURRENT_DESKTOP': 'KDE', 'XDG_SESSION_DESKTOP': 'Treeland',
            'KDE_SESSION_VERSION': '6'}, ('kde', 'kwin_wayland')),
    ]
    for desktop_vars, expected in cases:
        processes = ('dde-session', expected[1]) if expected[1] != 'treeland' else ('dde-session',)
        found = _detected(desktop_vars, processes)
        assert found == expected, (desktop_vars, found)

# End of file #
