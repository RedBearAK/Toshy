#!/usr/bin/env python3
"""
tests/test_companion_unknown_compositor.py

The companion start gate in a Wayland session that runs a compositor the detection does not
know (weston, cage, dwl), through the real detection ('env_context') and the real gate
('gate_companion') in a made-up session ('companion_gate_standins.SessionWorld'):

  - the display is up (WAYLAND_DISPLAY names a socket of this user's), no desktop and no window
    manager identified: the COSMIC, KWin and Polo companions exit as "not mine" (no "too
    early" exit, so no restarts up to the start limit); the wlroots companion starts as before;
  - without that socket (not there yet, a plain file, a '.lock' name, a relative name with a
    slash) the three exit "too early" (status 75) as before;
  - a desktop identified without its window manager running yet (KDE before 'kwin_wayland')
    stays "too early" for KWin even with the socket there.
"""
__version__ = '20261223'

import io
import os
import sys
import contextlib

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from tests.companion_gate_standins import SessionWorld
from toshy_common.env_context import detect_environment
from toshy_common.companion_gate import (gate_companion, wayland_display_up, VERDICT_NOT_MINE,
                                         VERDICT_START, TOO_EARLY_EXIT_STATUS)

COMPANIONS = ('cosmic', 'kwin', 'polo', 'wlroots')
NOT_MINE, START, TOO_EARLY = VERDICT_NOT_MINE, VERDICT_START, 'too_early'


def _gate_outcomes(world_kwargs):
    """{companion: verdict kind, or 'too_early' for the exit with status 75}, and the lines
    the gate logged."""
    outcomes = {}
    logged = []
    for name in COMPANIONS:
        with SessionWorld(**world_kwargs), contextlib.redirect_stdout(io.StringIO()):
            try:
                verdict, _ = gate_companion(name, detect_environment, logged.append, 'PFX')
                outcomes[name] = verdict.kind
            except SystemExit as exit_info:
                assert exit_info.code == TOO_EARLY_EXIT_STATUS, exit_info.code
                outcomes[name] = TOO_EARLY
    return outcomes, logged


UNKNOWN_MINE = {'cosmic': NOT_MINE, 'kwin': NOT_MINE, 'polo': NOT_MINE, 'wlroots': START}
UNKNOWN_EARLY = {'cosmic': TOO_EARLY, 'kwin': TOO_EARLY, 'polo': TOO_EARLY, 'wlroots': START}


def test_unknown_compositor_with_its_socket():
    cases = [
        ('weston', dict(env={'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-1'},
                        processes=('weston', 'weston-keyboard'), wayland_sockets=('wayland-1',))),
        ('cage from a text console', dict(env={'XDG_SESSION_TYPE': 'tty',
                                               'WAYLAND_DISPLAY': 'wayland-0'},
                                          processes=('cage', 'firefox'),
                                          wayland_sockets=('wayland-0',))),
        ('dwl on a second display', dict(env={'XDG_SESSION_TYPE': 'wayland',
                                              'WAYLAND_DISPLAY': 'wayland-3'},
                                         processes=('dwl', 'foot', 'dwl'),
                                         wayland_sockets=('wayland-0', 'wayland-3'))),
    ]
    for label, world_kwargs in cases:
        outcomes, logged = _gate_outcomes(world_kwargs)
        assert outcomes == UNKNOWN_MINE, (label, outcomes, logged)
        assert logged == [], (label, logged)


def test_without_a_usable_socket_it_is_still_too_early():
    cases = [
        ('socket not there yet', dict(env={'XDG_SESSION_TYPE': 'wayland',
                                           'WAYLAND_DISPLAY': 'wayland-2'},
                                      processes=('weston',))),
        ('a plain file', dict(env={'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-7'},
                              processes=('cage',))),
        ('a lock name', dict(env={'XDG_SESSION_TYPE': 'wayland',
                                  'WAYLAND_DISPLAY': 'wayland-9.lock'}, processes=('dwl',))),
        ('a name with a slash', dict(env={'XDG_SESSION_TYPE': 'wayland',
                                          'WAYLAND_DISPLAY': 'sub/wayland-1'},
                                     processes=('weston',), wayland_sockets=('wayland-1',))),
    ]
    for label, world_kwargs in cases:
        outcomes, logged = _gate_outcomes(world_kwargs)
        assert outcomes == UNKNOWN_EARLY, (label, outcomes)
        assert len(logged) == 3 and all('Too early to start' in line for line in logged), logged


def test_identified_desktop_keeps_waiting_for_its_window_manager():
    """KDE before 'kwin_wayland' shows in the process list, its socket there: KWin is still
    "too early" (the desktop is identified, so the unknown-compositor rule does not apply);
    the others are "not mine" from the desktop name as before."""
    outcomes, _ = _gate_outcomes(dict(env={'XDG_SESSION_TYPE': 'wayland',
                                           'WAYLAND_DISPLAY': 'wayland-0',
                                           'XDG_CURRENT_DESKTOP': 'KDE'},
                                      processes=('plasmashell', 'ksmserver'),
                                      wayland_sockets=('wayland-0',)))
    assert outcomes == {'cosmic': NOT_MINE, 'kwin': TOO_EARLY, 'polo': NOT_MINE,
                        'wlroots': START}, outcomes


def test_display_up_reader():
    """wayland_display_up() on odd input never raises and says True only for a socket."""
    with SessionWorld(env={}, wayland_sockets=('wayland-4',)) as world:
        runtime = world.runtime_path
        assert wayland_display_up({'WAYLAND_DISPLAY': 'wayland-4', 'XDG_RUNTIME_DIR': runtime})
        assert wayland_display_up({'WAYLAND_DISPLAY': os.path.join(runtime, 'wayland-4'),
                                   'XDG_RUNTIME_DIR': ''})
        for odd in ({}, {'WAYLAND_DISPLAY': ''}, {'WAYLAND_DISPLAY': 'wayland-4'},
                    {'WAYLAND_DISPLAY': 'wayland-4', 'XDG_RUNTIME_DIR': 'relative/dir'},
                    {'WAYLAND_DISPLAY': 'wayland-7', 'XDG_RUNTIME_DIR': runtime},
                    {'WAYLAND_DISPLAY': 'wayland-9.lock', 'XDG_RUNTIME_DIR': runtime},
                    {'WAYLAND_DISPLAY': 42, 'XDG_RUNTIME_DIR': runtime},
                    {'WAYLAND_DISPLAY': 'wayland-4\x00x', 'XDG_RUNTIME_DIR': runtime}):
            assert wayland_display_up(odd) is False, odd

# End of file #
