#!/usr/bin/env python3
"""
tests/test_companion_start_paths.py

Drives the start path of each window context D-Bus service (COSMIC, KWin, Polo, wlroots) in a
made-up session ('companion_gate_standins.SessionWorld': session variables, a fake '/proc', a
'ps ax' listing, a runtime folder of its own) and checks the exit status and the message of the
three outcomes:

  - "too early": the session cannot be told yet, or (COSMIC, wlroots) the Wayland display
    cannot be reached although the session is theirs. Exit status 75 and one "Too early" line.
    This includes the case reproduced in a COSMIC guest: 'tty' with the desktop name, the
    session type resolved to 'wayland' from the process list, no WAYLAND_DISPLAY, the connect
    refused.
  - "not mine": another desktop's session. Exit status 0 and the service's own message, as
    before.
  - the normal start: the service script loads to the end (main() is not called) and, for
    COSMIC and wlroots, the Wayland connect goes through without an exit.

Each service script is loaded with stand-ins for dbus, GLib, pywayland, the xwaykeyz logger
(which records the lines) and the generated protocol modules; the environment detection and the
companion gate are the real ones. Nothing is connected, no bus is used, and the write of the
process name to '/proc/self/comm', the signal handlers and every sleep are suppressed.

Runnable standalone (accumulates a score in main) and collectable by pytest (each test asserts and
returns a bool).
"""
__version__ = '20261223'

import os
import sys
import time
import types
import signal
import builtins
import importlib.util
import importlib.machinery

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

from tests.companion_gate_standins import SessionWorld, QUIET_LISTING, COSMIC_LISTING, report, finish
from toshy_common.companion_gate import TOO_EARLY_EXIT_STATUS

SERVICE_PATHS = {
    'cosmic':   os.path.join(SHIPPED_DIR, 'cosmic-dbus-service', 'toshy_cosmic_dbus_service.py'),
    'kwin':     os.path.join(SHIPPED_DIR, 'kwin-dbus-service', 'toshy_kwin_dbus_service.py'),
    'polo':     os.path.join(SHIPPED_DIR, 'polo-dbus-service', 'toshy_polo_dbus_service.py'),
    'wlroots':  os.path.join(SHIPPED_DIR, 'wlroots-dbus-service', 'toshy_wlroots_dbus_service.py'),
}

NOT_MINE_LINES = {
    'cosmic':   'TOSHY_COSMIC_DBUS_SVC: Probably not COSMIC desktop environment. Exiting.',
    'kwin':     'TOSHY_KWIN_DBUS_SVC: Not a kwin_wayland environment. Exiting.',
    'polo':     'TOSHY_POLO_DBUS_SVC: Not a Polo environment. Exiting.',
    'wlroots':  'TOSHY_WLR_DBUS_SVC: Probably not a wlroots environment. Exiting.',
}


class _LogRecorder:
    def __init__(self):
        self.lines = []

    def __call__(self, *args, **kwargs):
        line = ' '.join(str(arg) for arg in args)
        line.encode('utf-8')
        self.lines.append(line)


class _StubDisplay:
    """pywayland's Display as the services use it. 'refuse' makes connect() fail the way the
    library does when no compositor listens at the display name."""

    refuse = False

    def __init__(self, *args, **kwargs):
        self.disconnected = False

    def connect(self):
        if _StubDisplay.refuse:
            raise ValueError('Unable to connect to display')

    def get_fd(self):
        return 99

    def get_registry(self):
        return types.SimpleNamespace(dispatcher={})

    def roundtrip(self):
        pass

    def flush(self):
        return 0

    def disconnect(self):
        self.disconnected = True


class _StubMainLoop:
    def quit(self):
        pass

    def run(self):
        pass


def _module(name, **attributes):
    module = types.ModuleType(name)
    module.__dict__.update(attributes)
    return module


def _stub_modules(logger):
    activated = types.SimpleNamespace(value=2)
    handle_class = types.SimpleNamespace(state=types.SimpleNamespace(activated=activated))
    protocol_names = {
        'protocols.wlr_foreign_toplevel_management_unstable_v1.zwlr_foreign_toplevel_manager_v1': dict(
            ZwlrForeignToplevelManagerV1=object, ZwlrForeignToplevelManagerV1Proxy=object,
            ZwlrForeignToplevelHandleV1=handle_class),
        'protocols.cosmic_toplevel_info_unstable_v1.zcosmic_toplevel_info_v1': dict(
            ZcosmicToplevelInfoV1=object, ZcosmicToplevelInfoV1Proxy=object, ZcosmicToplevelHandleV1=handle_class),
        'protocols.ext_foreign_toplevel_list_v1.ext_foreign_toplevel_list_v1': dict(
            ExtForeignToplevelListV1=object, ExtForeignToplevelListV1Proxy=object, ExtForeignToplevelHandleV1=object),
    }
    modules = {
        'dbus': _module('dbus', SessionBus=lambda: None),
        'dbus.service': _module('dbus.service', Object=object, BusName=lambda *a, **k: None,
                                method=lambda *a, **k: (lambda func: func)),
        'dbus.mainloop': _module('dbus.mainloop'),
        'dbus.mainloop.glib': _module('dbus.mainloop.glib', DBusGMainLoop=lambda **k: None),
        'dbus.exceptions': _module('dbus.exceptions', DBusException=Exception),
        'gi': _module('gi'),
        'gi.repository': _module('gi.repository', GLib=types.SimpleNamespace(
            MainLoop=_StubMainLoop, IO_IN=1, IO_ERR=8, IO_HUP=16)),
        'pywayland': _module('pywayland'),
        'pywayland.client': _module('pywayland.client', Display=_StubDisplay),
        'xwaykeyz': _module('xwaykeyz'),
        'xwaykeyz.lib': _module('xwaykeyz.lib'),
        'xwaykeyz.lib.logger': _module('xwaykeyz.lib.logger', VERBOSE=False, debug=logger, error=logger),
    }
    for full_name, attributes in protocol_names.items():
        parts = full_name.split('.')
        for depth in range(1, len(parts)):
            modules.setdefault('.'.join(parts[:depth]), _module('.'.join(parts[:depth])))
        modules[full_name] = _module(full_name, **attributes)
    for name, module in modules.items():
        parent, _, child = name.rpartition('.')
        if parent in modules:
            setattr(modules[parent], child, module)
    return modules


_load_count = [0]


def _start(companion, world_kwargs, refuse_connect=False, connect=True, offers_interface=True):
    """Load the companion's script in the session of 'world_kwargs' and, when it loads and
    'connect' is set (COSMIC, wlroots), connect a WaylandClient; for wlroots, then run its
    interface check with a compositor that offers the toplevel manager or not
    ('offers_interface'). Returns '(exit status or None, logged lines, sleeps asked for)'."""
    logger = _LogRecorder()
    stubs = _stub_modules(logger)
    saved_modules = {name: sys.modules.get(name) for name in stubs}
    saved_open, saved_signal, saved_sleep = builtins.open, signal.signal, time.sleep
    saved_path = list(sys.path)
    sleeps = []

    def open_without_comm(file, *args, **kwargs):
        if file == '/proc/self/comm':
            return saved_open(os.devnull, *args, **kwargs)
        return saved_open(file, *args, **kwargs)

    _load_count[0] += 1
    module_name = f'toshy_{companion}_dbus_service_start_path_{_load_count[0]}'
    exit_status = None
    _StubDisplay.refuse = refuse_connect
    with SessionWorld(**world_kwargs):
        sys.modules.update(stubs)
        builtins.open = open_without_comm
        signal.signal = lambda *args: None
        time.sleep = sleeps.append
        try:
            loader = importlib.machinery.SourceFileLoader(module_name, SERVICE_PATHS[companion])
            spec = importlib.util.spec_from_loader(loader.name, loader)
            service = importlib.util.module_from_spec(spec)
            loader.exec_module(service)
            if connect and hasattr(service, 'WaylandClient'):
                service.wl_client = service.WaylandClient()
                service.wl_client.connect()
                if companion == 'wlroots':
                    if offers_interface:
                        service.wl_client.toplevel_manager = types.SimpleNamespace(dispatcher={})
                    service.check_interface_availability()
        except SystemExit as exit_err:
            exit_status = exit_err.code
        finally:
            builtins.open, signal.signal, time.sleep = saved_open, saved_signal, saved_sleep
            sys.path[:] = saved_path
            _StubDisplay.refuse = False
            for name, previous in saved_modules.items():
                if previous is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = previous
    return exit_status, logger.lines, sleeps


def _too_early_lines(lines):
    return [line for line in lines if 'Too early to start' in line]


def _check_too_early(label_str, companion, world_kwargs, reason_text, refuse_connect=False):
    status, lines, _ = _start(companion, world_kwargs, refuse_connect=refuse_connect)
    early = _too_early_lines(lines)
    return report(f'{companion}, {label_str}: exit {status!r}, lines {early!r}',
                  status == TOO_EARLY_EXIT_STATUS and len(early) == 1 and reason_text in early[0]
                  and NOT_MINE_LINES[companion] not in lines)


def _check_not_mine(label_str, companion, world_kwargs):
    status, lines, sleeps = _start(companion, world_kwargs)
    return report(f'{companion}, {label_str}: exit {status!r}, lines {lines[-1:]!r}',
                  status == 0 and NOT_MINE_LINES[companion] in lines
                  and not _too_early_lines(lines))


def _check_start(label_str, companion, world_kwargs):
    status, lines, _ = _start(companion, world_kwargs)
    return report(f'{companion}, {label_str}: exit {status!r}',
                  status is None and not _too_early_lines(lines)
                  and NOT_MINE_LINES[companion] not in lines)


COSMIC_FIRST_STEP = dict(env={'XDG_SESSION_TYPE': 'tty', 'XDG_CURRENT_DESKTOP': 'COSMIC'},
                         processes=('cosmic-comp', 'Xwayland', 'cosmic-panel'),
                         listing=COSMIC_LISTING, wayland_sockets=('wayland-1',))
COSMIC_SESSION = dict(env={'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-1',
                           'DISPLAY': ':1', 'XDG_CURRENT_DESKTOP': 'COSMIC'},
                      processes=('cosmic-comp', 'Xwayland', 'cosmic-panel'),
                      wayland_sockets=('wayland-1',))
KDE_SESSION = dict(env={'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-0',
                        'XDG_CURRENT_DESKTOP': 'KDE', 'KDE_SESSION_VERSION': '6'},
                   processes=('kwin_wayland', 'plasmashell'), wayland_sockets=('wayland-0',))
KDE_BEFORE_KWIN = dict(env={'XDG_SESSION_TYPE': 'wayland', 'XDG_CURRENT_DESKTOP': 'KDE',
                            'KDE_SESSION_VERSION': '6'}, processes=('plasmashell', 'ksmserver'))
GNOME_SESSION = dict(env={'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-0',
                          'XDG_CURRENT_DESKTOP': 'GNOME'}, processes=('gnome-shell',))
MATE_POLO_SESSION = dict(env={'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-0',
                              'XDG_CURRENT_DESKTOP': 'MATE'}, processes=('polo', 'mate-panel'))
MATE_BEFORE_POLO = dict(env={'XDG_SESSION_TYPE': 'wayland', 'XDG_CURRENT_DESKTOP': 'MATE'},
                        processes=('mate-panel',))
CONSOLE_SWAY = dict(env={'XDG_SESSION_TYPE': 'tty', 'WAYLAND_DISPLAY': 'wayland-1',
                         'XDG_CURRENT_DESKTOP': 'sway'}, processes=('sway', 'waybar'),
                    wayland_sockets=('wayland-1',))
BARE_RIVER = dict(env={'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-2'},
                  processes=('river',), wayland_sockets=('wayland-2',))
XFCE_X11 = dict(env={'XDG_SESSION_TYPE': 'x11', 'DISPLAY': ':0', 'XDG_CURRENT_DESKTOP': 'XFCE'},
                processes=('xfwm4', 'Xorg'), x_sockets=('X0',))
TEXT_CONSOLE = dict(env={'XDG_SESSION_TYPE': 'tty'}, listing=QUIET_LISTING)


def test_cosmic_start_paths() -> bool:
    print('test_cosmic_start_paths')
    results_lst = [
        _check_too_early('the reproduced case (tty, resolved wayland from the process list, '
                         'no WAYLAND_DISPLAY, connect refused)', 'cosmic', COSMIC_FIRST_STEP,
                         "cannot connect to the Wayland display (WAYLAND_DISPLAY=''): "
                         "Unable to connect to display", refuse_connect=True),
        _check_too_early('first step without a Wayland program in the listing', 'cosmic',
                         dict(COSMIC_FIRST_STEP, listing=QUIET_LISTING),
                         "the session type resolved to 'tty'"),
        _check_too_early('complete session, compositor not listening yet', 'cosmic', COSMIC_SESSION,
                         "(WAYLAND_DISPLAY='wayland-1')", refuse_connect=True),
        _check_not_mine('KDE session', 'cosmic', KDE_SESSION),
        _check_not_mine('bare river session without a desktop name', 'cosmic', BARE_RIVER),
        _check_not_mine('X11 session', 'cosmic', XFCE_X11),
        _check_start('COSMIC session', 'cosmic', COSMIC_SESSION),
        _check_start('first step when the default display connects', 'cosmic', COSMIC_FIRST_STEP),
    ]
    return finish('test_cosmic_start_paths', results_lst)


def test_kwin_start_paths() -> bool:
    print('test_kwin_start_paths')
    results_lst = [
        _check_too_early('KDE before kwin_wayland is listed', 'kwin', KDE_BEFORE_KWIN,
                         "do not tell yet whether this is a kwin_wayland session"),
        _check_too_early('text console', 'kwin', TEXT_CONSOLE, "the session type resolved to 'tty'"),
        _check_not_mine('GNOME session', 'kwin', GNOME_SESSION),
        _check_not_mine('compositor started from a text console', 'kwin', CONSOLE_SWAY),
        _check_start('KDE session', 'kwin', KDE_SESSION),
        _check_start('KDE first step, before the display variables', 'kwin',
                     dict(KDE_BEFORE_KWIN, processes=('kwin_wayland', 'plasmashell'))),
    ]
    return finish('test_kwin_start_paths', results_lst)


def test_polo_start_paths() -> bool:
    print('test_polo_start_paths')
    results_lst = [
        _check_too_early('MATE before polo is listed', 'polo', MATE_BEFORE_POLO,
                         "do not tell yet whether this is a Polo session"),
        _check_too_early('empty session type', 'polo', dict(env={'XDG_SESSION_TYPE': ''}),
                         "the session type resolved to 'none_detected'"),
        _check_not_mine('KDE session', 'polo', KDE_SESSION),
        _check_not_mine('X11 session', 'polo', XFCE_X11),
        _check_start('Polo session', 'polo', MATE_POLO_SESSION),
    ]
    return finish('test_polo_start_paths', results_lst)


def test_wlroots_start_paths() -> bool:
    print('test_wlroots_start_paths')
    results_lst = [
        _check_too_early('text console', 'wlroots', TEXT_CONSOLE, "the session type resolved to 'tty'"),
        _check_too_early('bare river, compositor not listening yet', 'wlroots', BARE_RIVER,
                         "(WAYLAND_DISPLAY='wayland-2')", refuse_connect=True),
        _check_not_mine('X11 session', 'wlroots', XFCE_X11),
        _check_start('compositor started from a text console', 'wlroots', CONSOLE_SWAY),
        _check_start('bare compositor without a desktop name', 'wlroots', BARE_RIVER),
    ]
    # Main's path when the compositor answers without the interface: still a clean exit 0
    status, lines, _ = _start('wlroots', GNOME_SESSION, offers_interface=False)
    results_lst.append(report(f'wlroots, GNOME answers without the interface: exit {status!r}',
                              status == 0 and NOT_MINE_LINES['wlroots'] in lines
                              and not _too_early_lines(lines)))
    return finish('test_wlroots_start_paths', results_lst)


def main() -> int:
    results_lst = []
    for test_func in (test_cosmic_start_paths, test_kwin_start_paths, test_polo_start_paths,
                      test_wlroots_start_paths):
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
