#!/usr/bin/env python3
"""
tests/test_spotlight_lxqt_launcher.py

Focused tests for the launcher slot on LXQt: the panel menu's key in
'lxqt/globalkeyshortcuts.conf' (user file over system files, Fancy Menu
over Main Menu, switched-off entries), missing and malformed files, and
Wayland sessions, where the file does not count.

Every file is planted in a temporary folder; the host's are never read.
"""
__version__ = '20261225'

import os
import sys
import types
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

# Stub sibling deps BEFORE package imports (proc_launcher pulls the
# xwaykeyz logger; logger not needed in isolated tests).
_fake_proc_launcher = types.ModuleType('toshy_common.proc_launcher')
_fake_proc_launcher.launch_detached = lambda args, **kwargs: False
sys.modules['toshy_common.proc_launcher'] = _fake_proc_launcher
_fake_logger = types.ModuleType('toshy_common.logger')
_fake_logger.debug = lambda *args, **kwargs: None
_fake_logger.error = lambda *args, **kwargs: None
_fake_logger.warn = lambda *args, **kwargs: None
_fake_logger.VERBOSE = False
sys.modules['toshy_common.logger'] = _fake_logger

from toshy_common.env_context import EnvironmentContext
from toshy_common.shortcut_detect.sc_det_result import (
    SOURCE_DEFAULTS_TABLE,
    SOURCE_LIVE_SETTINGS,
    STATUS_DISABLED,
    STATUS_RESOLVED,
)
from toshy_common.spotlight_input import SLOT_LAUNCHER_UI, resolve_outputs


_FANCY_PATH = '/panel/fancymenu/show_hide'
_MAIN_PATH  = '/panel/mainmenu/show_hide'

_LIVE_SUPER     = (STATUS_RESOLVED, 'Super', SOURCE_LIVE_SETTINGS)
_TABLE_ALT_F1   = (STATUS_RESOLVED, 'Alt-F1', SOURCE_DEFAULTS_TABLE)
_LIVE_DISABLED  = (STATUS_DISABLED, None, SOURCE_LIVE_SETTINGS)

# Entries around the menu's, as in Lubuntu's file.
_OTHER_ENTRIES = '''[General]
AllowGrabLocks=false
MultipleActionsBehaviour=first

[Meta%2BD.15]
Comment=Show desktop
Enabled=true
path=/panel/showdesktop/show_hide

[Print.29]
Comment=screen shot
Enabled=true
Exec=screengrab

'''


def _entry(section_str: str, action_path: str, enabled_line: str = 'Enabled=true') -> str:
    return f'[{section_str}]\nComment=Show/hide main menu\n{enabled_line}\npath={action_path}\n\n'


def _check(label_str: str, ok: bool) -> bool:
    print(f'  [{"PASS" if ok else "FAIL"}] {label_str}')
    return ok


def _launcher(user_data=None, system_data_lst=(), session_type='x11', window_mgr='openbox') -> tuple:
    """Plant the given file contents (str or bytes) and resolve the slot."""
    saved_dct = {name: os.environ.get(name) for name in ('XDG_CONFIG_HOME', 'XDG_CONFIG_DIRS')}
    with tempfile.TemporaryDirectory() as temp_dir:
        user_dir = os.path.join(temp_dir, 'user')
        system_dirs_lst = [os.path.join(temp_dir, f'system-{idx}')
                            for idx in range(max(1, len(system_data_lst)))]
        for config_dir, data in [(user_dir, user_data), *zip(system_dirs_lst, system_data_lst)]:
            if data is None:
                continue
            os.makedirs(os.path.join(config_dir, 'lxqt'))
            with open(os.path.join(config_dir, 'lxqt', 'globalkeyshortcuts.conf'), 'wb') as file_obj:
                file_obj.write(data if isinstance(data, bytes) else data.encode('utf-8'))
        os.environ['XDG_CONFIG_HOME'] = user_dir
        os.environ['XDG_CONFIG_DIRS'] = ':'.join(system_dirs_lst)
        try:
            result = resolve_outputs(EnvironmentContext(
                DESKTOP_ENV='lxqt', SESSION_TYPE=session_type,
                WINDOW_MGR=window_mgr))[SLOT_LAUNCHER_UI]
        finally:
            for name, value in saved_dct.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
    return (result.status, result.combo, result.source)


def test_menu_key_from_user_file() -> bool:
    print('\n--- LXQt: menu key in the user file ---')
    all_ok = True
    for section_str, expected_combo in (
            ('Super_L.32', 'Super'),
            ('Alt%2BF1.11', 'Alt-F1'),
            ('Control%2BAlt%2BSpace.7', 'C-Alt-Space'),
            ('Shift%2BMeta%2BM', 'Shift-Super-M')):
        all_ok &= _check(f'{section_str!r} gives {expected_combo}',
            _launcher(_OTHER_ENTRIES + _entry(section_str, _FANCY_PATH))
            == (STATUS_RESOLVED, expected_combo, SOURCE_LIVE_SETTINGS))
    all_ok &= _check('Main Menu entry alone counts',
        _launcher(_entry('Super_L.4', _MAIN_PATH)) == _LIVE_SUPER)
    all_ok &= _check('Fancy Menu wins over an earlier Main Menu entry',
        _launcher(_entry('Alt%2BF1.3', _MAIN_PATH) + _entry('Super_L.9', _FANCY_PATH)) == _LIVE_SUPER)
    all_ok &= _check('no Enabled line means enabled',
        _launcher(_entry('Super_L.2', _FANCY_PATH, enabled_line='')) == _LIVE_SUPER)
    return all_ok


def test_switched_off_entries() -> bool:
    print('\n--- LXQt: switched-off entries ---')
    off_entry = _entry('Alt%2BF1.11', _FANCY_PATH, 'Enabled=false')
    all_ok = _check('the only entry is off: DISABLED, no default',
        _launcher(off_entry) == _LIVE_DISABLED)
    all_ok &= _check('a second entry that is on is used',
        _launcher(off_entry + _entry('Super_L.12', _FANCY_PATH)) == _LIVE_SUPER)
    return all_ok


def test_system_files() -> bool:
    print('\n--- LXQt: system files ---')
    system_lst = [_entry('Super_L.32', _FANCY_PATH), _entry('Alt%2BF3.2', _FANCY_PATH)]
    all_ok = _check('no user file: the first system folder wins',
        _launcher(None, system_lst) == _LIVE_SUPER)
    all_ok &= _check('a user file without a menu entry hides the system files',
        _launcher(_OTHER_ENTRIES, system_lst) == _TABLE_ALT_F1)
    return all_ok


def test_missing_and_malformed_files() -> bool:
    print('\n--- LXQt: missing and malformed files ---')
    all_ok = _check('no file at all: default Alt-F1', _launcher() == _TABLE_ALT_F1)
    for label_str, user_data in (
            ('empty file', ''),
            ('not text', b'\x00\xff\xfe[\x80=\n]]\n=\n'),
            ('entry without a section', f'Enabled=true\npath={_FANCY_PATH}\n'),
            ('empty section name', _entry('', _FANCY_PATH)),
            ('unknown key name', _entry('Alt%2BNoSuchKey.5', _FANCY_PATH)),
            ('broken escape', _entry('Alt%2F1%.5', _FANCY_PATH)),
            ('command entry with the menu path',
                _entry('Super_L.5', _FANCY_PATH, 'Exec=screengrab'))):
        all_ok &= _check(f'{label_str}: default Alt-F1', _launcher(user_data) == _TABLE_ALT_F1)
    all_ok &= _check('section without its closing bracket still reads',
        _launcher(f'[Super_L.8\npath={_FANCY_PATH}\n') == _LIVE_SUPER)
    return all_ok


def test_session_type() -> bool:
    print('\n--- LXQt: Wayland sessions ignore the file ---')
    user_data = _entry('Meta%2BF7.32', _FANCY_PATH)
    all_ok = True
    for window_mgr, expected_combo in (
            ('labwc', 'Alt-F1'), ('niri', 'Alt-F1'), ('kwin_wayland', 'Alt-F1'), (None, 'Alt-F1'),
            ('sway', 'Alt-Space'), ('river', 'Alt-Space'), ('wayfire', 'Super'),
            ('hyprland', 'Super')):
        all_ok &= _check(f'Wayland with {window_mgr!r}: {expected_combo}',
            _launcher(user_data, session_type='wayland', window_mgr=window_mgr)
            == (STATUS_RESOLVED, expected_combo, SOURCE_DEFAULTS_TABLE))
    all_ok &= _check('session type not known: the file is read',
        _launcher(user_data, session_type=None)
        == (STATUS_RESOLVED, 'Super-F7', SOURCE_LIVE_SETTINGS))
    return all_ok


def main():
    results_lst = [
        test_menu_key_from_user_file(),
        test_switched_off_entries(),
        test_system_files(),
        test_missing_and_malformed_files(),
        test_session_type(),
    ]
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
