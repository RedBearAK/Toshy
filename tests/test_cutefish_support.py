#!/usr/bin/env python3
"""
tests/test_cutefish_support.py

Cutefish 1.0, which has a compositor of its own, and the older versions, which run KWin under the
same desktop name:

  - what is detected in each, and that the older ones get neither the new window context method
    nor the new shortcuts;
  - the distro ID 'cutefish' in the installer;
  - the launcher key and the config's shortcuts for the new one, taken from the config by name and
    run with the keymapper's real matchProps() and keymap(), because loading the whole config needs
    a running Toshy environment.
"""
__version__ = '20261229'

import io
import os
import ast
import sys
import contextlib

from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

from xwaykeyz import config_api                 # noqa: E402
from xwaykeyz.config_api import C               # noqa: E402

from tests import proc_launcher_loader          # noqa: E402, F401
from tests.companion_gate_standins import SessionWorld                  # noqa: E402
from tests.test_omarchy_distro_id import (_detected_id_and_version, _installer_dispatch_method,
                                            _installer_package_group, installer)     # noqa: E402
from toshy_common.env_context import EnvironmentContext, detect_environment          # noqa: E402
from toshy_common.screenshots.sshot_defaults import (SLOT_AREA_TO_FILE, SLOT_FULLSCREEN_TO_FILE,
                                                        SLOT_INTERACTIVE_UI, SLOT_WINDOW_TO_FILE)   # noqa: E402
from toshy_common.screenshots.sshot_resolver import resolve_outputs as resolve_screenshots    # noqa: E402
from toshy_common.spotlight_input import SLOT_LAUNCHER_UI, resolve_outputs           # noqa: E402

CONFIG_PATH = os.path.join(SHIPPED_DIR, 'default-toshy-config', 'toshy_config.py')
NEW_COMPOSITOR = 'cutefish-compositor'

CUTEFISH_OS_RELEASE = [
    'PRETTY_NAME="Cutefish 1.0"',
    'NAME="Cutefish"',
    'VERSION_ID="1.0"',
    'ID=cutefish',
    'ID_LIKE=debian',
]


def _detected(session_type, desktop_var, processes):
    env = {'XDG_SESSION_TYPE': session_type, 'DISPLAY': ':0'}
    if desktop_var:
        env['XDG_CURRENT_DESKTOP'] = desktop_var
    sockets = ()
    if session_type == 'wayland':
        env['WAYLAND_DISPLAY'] = 'wayland-0'
        sockets = ('wayland-0',)
    with SessionWorld(env=env, processes=processes, wayland_sockets=sockets, x_sockets=('X0',)), \
            contextlib.redirect_stdout(io.StringIO()):
        found = detect_environment()
    return found.SESSION_TYPE, found.DESKTOP_ENV, found.WINDOW_MGR


def test_new_and_old_versions_are_told_apart():
    cases = [
        ('wayland', 'Cutefish', ('dbus-daemon', NEW_COMPOSITOR, 'Xwayland', 'cutefish-dock'), 'cutefish', NEW_COMPOSITOR),
        ('wayland', None, ('cutefish-session', 'foot', NEW_COMPOSITOR), 'none_detected', NEW_COMPOSITOR),
        # Older versions; 'cutefish-xembed' is only another program with the same start
        ('x11', 'Cutefish', ('cutefish-session', 'kwin_x11', 'cutefish-xembed'), 'cutefish', 'kwin_x11'),
        ('x11', 'Cutefish', ('kwin', 'cutefish-dock', 'cutefish-panel'), 'cutefish', 'kwin'),
        ('wayland', 'Cutefish', ('cutefish-session', 'kwin_wayland'), 'cutefish', 'kwin_wayland'),
    ]
    for session_type, desktop_var, processes, desktop_env, compositor in cases:
        found = _detected(session_type, desktop_var, processes)
        assert found == (session_type, desktop_env, compositor), (processes, found)


def test_the_distro_is_installed_like_debian():
    assert _detected_id_and_version(CUTEFISH_OS_RELEASE) == ('cutefish', '1.0')
    assert 'cutefish' in installer.get_supported_distro_ids_lst()
    assert _installer_package_group('cutefish') == _installer_package_group('debian') == 'debian-based'
    assert _installer_dispatch_method('cutefish') == _installer_dispatch_method('debian') is not None


def test_the_launcher_key_belongs_to_the_new_compositor(tmp_path, monkeypatch):
    monkeypatch.setenv('PATH', str(tmp_path))       # no D-Bus tool, so no answer from a real desktop
    combos = {}
    for window_mgr in (NEW_COMPOSITOR, 'kwin_x11', 'kwin'):
        with contextlib.redirect_stdout(io.StringIO()):
            results = resolve_outputs(EnvironmentContext(DESKTOP_ENV='cutefish', WINDOW_MGR=window_mgr))
        combos[window_mgr] = results[SLOT_LAUNCHER_UI].combo
    assert combos[NEW_COMPOSITOR] == 'Super-Esc'
    assert 'Super-Esc' not in (combos['kwin_x11'], combos['kwin']), combos


def test_the_screenshot_keys_belong_to_the_new_compositor():
    combos = {}
    for window_mgr in (NEW_COMPOSITOR, 'kwin_x11', None):
        with contextlib.redirect_stdout(io.StringIO()):
            results = resolve_screenshots(EnvironmentContext(DESKTOP_ENV='cutefish', WINDOW_MGR=window_mgr))
        combos[window_mgr] = [results[slot].combo for slot in (
            SLOT_FULLSCREEN_TO_FILE, SLOT_AREA_TO_FILE, SLOT_INTERACTIVE_UI, SLOT_WINDOW_TO_FILE)]
    assert combos[NEW_COMPOSITOR] == ['Shift-Print', 'Shift-Super-Print', 'Print', None]
    assert combos['kwin_x11'] == combos[None] == ['Print', 'Shift-Print', None, 'Alt-Print']


WANTED_NAMES = {'toRgxStr', 'terminals', 'termStr', 'hmp_is_terminal', 'hmp_is_term_cutefish_term',
                'filemanagers', 'filemanagerStr', 'hmp_is_filemanager', 'hmp_is_cutefish_filemgr'}
WANTED_KEYMAPS = {'Overrides for Cutefish File Manager - Finder Mods', 'General File Managers - Finder Mods',
                    'Cutefish Terminal overrides', 'General Terminals',
                    'GenGUI overrides: not Chromebook', 'General GUI'}


def _name_of(node):
    if isinstance(node, ast.FunctionDef):
        return node.name
    if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and node.value.args:
        if getattr(node.value.func, 'id', None) == 'keymap':
            return node.value.args[0].value
    return None


class Config:
    """The wanted part of the config for one window manager, asked what it sends in a window."""

    def __init__(self, window_mgr):
        with open(CONFIG_PATH, encoding='utf-8') as config_file:
            tree = ast.parse(config_file.read())
        wanted = WANTED_NAMES | WANTED_KEYMAPS
        blocks = [node for node in tree.body if isinstance(node, ast.If)
                    and 'cutefish-compositor' in ast.unparse(node.test)]
        assert len(blocks) == 4
        nodes = [node for node in tree.body if _name_of(node) in wanted or node in blocks]
        assert {_name_of(node) for node in nodes} - {None} == wanted
        self.config = {name: getattr(config_api, name) for name in dir(config_api) if name[0] != '_'}
        self.config.update({name: lambda *args: None for name in ('toggle_forced_numpad', 'isNumlockClearKey')})
        self.config.update(clas='clas', name='name', ignore_combo='ignored', WINDOW_MGR=window_mgr,
                            iEF2NT=lambda: 'enter-state', iEF2=lambda combo, *args: combo,
                            DESKTOP_ENV='cutefish', cnfg=SimpleNamespace(screen_has_focus=True),
                            ctx_ovl_finder_mods=True, ctx_ovl_terminal_ergo=True, ctx_ovl_macos_globals=True,
                            ctx_kbd_is_chromebook=False, ctx_app_is_remote=False, ctx_vscode_in_terminal=False)
        self.mode_checks = []
        self.config.update(ntfy=SimpleNamespace(send_notification='the sender'),
                            cutefish_keyboard=SimpleNamespace(start_mode_check=self.mode_checks.append))
        self.guards = []
        self.config['timeouts'] = lambda **rule: self.guards.append(rule)
        registered = len(config_api._KEYMAPS)
        try:
            exec(compile(ast.Module(body=nodes, type_ignores=[]), CONFIG_PATH, 'exec'), self.config)
            self.keymaps = config_api._KEYMAPS[registered:]
        finally:
            del config_api._KEYMAPS[registered:]

    def sent(self, shortcut, wm_class):
        # The keymapper registers 'Super' and 'Shift' as the left and the right key
        shortcut = C(shortcut.replace('Super', 'LSuper').replace('Shift', 'LShift'))
        window = SimpleNamespace(wm_class=wm_class, wm_name='any title', device_name='Some keyboard',
                                    capslock_on=False, numlock_on=True)
        self.config['ctx_app_is_terminal'] = self.config['hmp_is_terminal'](window)
        for keymap in self.keymaps:
            if keymap.matches(window) and shortcut in keymap:
                target = keymap[shortcut]
                combos = [item for item in target if isinstance(item, type(C('RC-a')))] \
                    if isinstance(target, list) else [target]
                return combos[0] if combos else target
        return None


@pytest.fixture(scope='module')
def cutefish():
    return Config(NEW_COMPOSITOR)


def test_shortcuts_in_apps_do_not_meet_cutefishs_own(cutefish):
    expected = {
        'RC-H': 'Super-Down', 'RC-M': 'Super-Down', 'Super-RC-F': 'Super-Up', 'Super-RC-Q': 'Super-L',
        'Super-Right': 'Super-Right_Brace', 'Super-Left': 'Super-Left_Brace', 'Super-Up': 'Super-Tab',
        'Super-V': 'Page_Down', 'Super-RC-V': 'Super-V', 'RC-Q': 'Alt-F4', 'RC-Tab': 'Alt-Tab',
        'RC-Grave': 'Super-Tab', 'Shift-RC-Grave': 'Super-Tab', 'Super-Down': 'ignored',
    }
    for wm_class in ('org.gnome.TextEditor', 'cutefish-settings', 'cutefish-filemanager'):
        for shortcut, target in expected.items():
            wanted = target if target == 'ignored' else C(target)
            assert cutefish.sent(shortcut, wm_class) == wanted, (wm_class, shortcut)
        assert cutefish.sent('RC-Space', wm_class) == C('Super-Esc')


def test_super_is_held_back_so_that_the_launchpad_stays_closed(cutefish):
    (guard,) = cutefish.guards
    assert guard['suspend'] > 0
    for wm_class, held_back in (('featherpad', True), ('', True), ('cutefish-terminal', False)):
        assert guard['when'](SimpleNamespace(wm_class=wm_class, wm_name='any title')) is held_back, wm_class
    assert Config('kwin_x11').guards == []


def test_the_start_checks_the_keyboard_mode_there_only(cutefish):
    assert cutefish.mode_checks == ['the sender']
    assert Config('kwin_x11').mode_checks == Config(None).mode_checks == []
    # The installer leaves the mode alone with the barebones config, so that one does not check it
    with open(os.path.join(os.path.dirname(CONFIG_PATH), 'toshy_config_barebones.py'), encoding='utf-8') as barebones:
        assert 'cutefish' not in barebones.read().lower()


def test_shortcuts_in_terminals(cutefish):
    expected = {'LC-Right': 'Super-Right_Brace', 'LC-Left': 'Super-Left_Brace', 'LC-RC-F': 'Super-Up',
                'LC-RC-Q': 'Super-L', 'LC-RC-V': 'Super-V', 'RC-C': 'C-Shift-C', 'RC-V': 'C-Shift-V',
                'RC-M': 'Super-Down', 'RC-H': 'Super-Down', 'RC-Grave': 'Super-Tab'}
    for wm_class in ('cutefish-terminal', 'org.kde.konsole'):
        for shortcut, target in expected.items():
            assert cutefish.sent(shortcut, wm_class) == C(target), (wm_class, shortcut)
    assert cutefish.sent('RC-K', 'cutefish-terminal') == C('Shift-C-K')
    assert cutefish.sent('RC-K', 'org.kde.konsole') is None


def test_file_manager_tabs(cutefish):
    for shortcut, target in {'Shift-RC-Left_Brace': 'C-Shift-Tab', 'Shift-RC-Right_Brace': 'C-Tab',
                                'Shift-RC-Left': 'C-Shift-Tab', 'RC-i': 'Alt-Enter',
                                'RC-Backspace': 'Delete'}.items():
        assert cutefish.sent(shortcut, 'cutefish-filemanager') == C(target), shortcut
    assert cutefish.sent('Shift-RC-Left_Brace', 'nemo') == C('C-Page_Up')


def test_older_versions_keep_the_general_shortcuts():
    for window_mgr in ('kwin_x11', 'kwin', None):
        older = Config(window_mgr)
        assert 'GenGUI overrides: Cutefish' not in [keymap.name for keymap in older.keymaps]
        assert older.sent('RC-H', 'org.gnome.TextEditor') == 'ignored'
        assert older.sent('Super-V', 'org.gnome.TextEditor') is None
        assert older.sent('LC-RC-F', 'cutefish-terminal') == C('Alt-F10')

# End of file #
