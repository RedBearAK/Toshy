#!/usr/bin/env python3
"""
tests/test_spotlight_old_desktops.py

Focused tests for the launcher slot on two older desktops: GNOME Classic
in the releases whose mode file switches the Overview off (the key of the
Applications menu, from either schema) and on (the Overview's key, as in a
plain GNOME session), and KDE 4 beside Plasma 5 and 6.

The mode files are planted in a temporary folder and the gsettings
subprocess is replaced by a fake; the host's are never read.
"""
__version__ = '20261229'

import os
import sys
import tempfile

from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from tests import proc_launcher_loader       # noqa: F401  (loads it without the keymapper too)
from toshy_common.env_context import EnvironmentContext
from toshy_common.shortcut_detect import sc_det_gsettings
from toshy_common.shortcut_detect.sc_det_result import (
    SOURCE_DEFAULTS_TABLE,
    SOURCE_LIVE_SETTINGS,
    STATUS_DISABLED,
    STATUS_RESOLVED,
)
from toshy_common.spotlight_input import SLOT_LAUNCHER_UI, resolve_outputs, spli_readers


_OVERVIEW_KEY   = ('org.gnome.shell.keybindings', 'toggle-overview')
_WM_MENU_KEY    = ('org.gnome.desktop.wm.keybindings', 'panel-main-menu')
_APPS_MENU_KEY  = ('org.gnome.shell.extensions.apps-menu', 'apps-menu-toggle-menu')

_NO_OVERVIEW    = '{"parentMode": "user", "hasOverview": false, "enabledExtensions": []}'
_WITH_OVERVIEW  = '{"parentMode": "user", "enabledExtensions": []}'

_CLASSIC_ENV    = {'XDG_CURRENT_DESKTOP': 'GNOME-Classic:GNOME'}

# The shipped values per release. Before 45 the installer leaves toggle-overview alone.
_BEFORE_41      = {_OVERVIEW_KEY: "['<Super>s']", _WM_MENU_KEY: "['<Alt>F1']"}
_FROM_41        = {_OVERVIEW_KEY: "['<Super>s']", _WM_MENU_KEY: '@as []',
                    _APPS_MENU_KEY: "['<Alt>F1']"}
_FROM_45        = {**_FROM_41, _OVERVIEW_KEY: "['<Shift><Control>space']"}

_LIVE_ALT_F1    = (STATUS_RESOLVED, 'Alt-F1', SOURCE_LIVE_SETTINGS)
_LIVE_SUPER_S   = (STATUS_RESOLVED, 'Super-s', SOURCE_LIVE_SETTINGS)


def _check(label_str: str, ok: bool) -> bool:
    print(f'  [{"PASS" if ok else "FAIL"}] {label_str}')
    return ok


def _launcher(de_maj_ver, values_dct, mode_files_lst=(), session_env=None, desktop_env='gnome') -> tuple:
    """Resolve the slot. mode_files_lst: the text of classic.json in each data
    folder, in order; None for a folder without one. The gsettings_get fake
    answers None for a missing schema or key."""
    def fake_get(schema_str, key_str):
        return values_dct.get((schema_str, key_str))

    with tempfile.TemporaryDirectory() as temp_dir:
        data_dirs_lst = []
        for idx, mode_text in enumerate(mode_files_lst or (None,)):
            modes_dir = os.path.join(temp_dir, f'data-{idx}', 'gnome-shell', 'modes')
            os.makedirs(modes_dir)
            data_dirs_lst.append(os.path.join(temp_dir, f'data-{idx}'))
            if mode_text is not None:
                with open(os.path.join(modes_dir, 'classic.json'), 'w', encoding='utf-8') as file_obj:
                    file_obj.write(mode_text)
        environ_dct = {name: value for name, value in os.environ.items()
                        if name not in ('XDG_CURRENT_DESKTOP', 'XDG_SESSION_DESKTOP', 'DESKTOP_SESSION')}
        environ_dct.update(session_env or {})
        environ_dct.update(XDG_DATA_DIRS=':'.join(data_dirs_lst), XDG_CONFIG_HOME=temp_dir)
        with mock.patch.dict(os.environ, environ_dct, clear=True), \
                mock.patch.object(sc_det_gsettings, 'gsettings_get', fake_get), \
                mock.patch.object(spli_readers, 'gsettings_get', fake_get):
            result = resolve_outputs(EnvironmentContext(
                DESKTOP_ENV=desktop_env, DE_MAJ_VER=de_maj_ver))[SLOT_LAUNCHER_UI]
    return (result.status, result.combo, result.source)


def test_classic_without_overview() -> bool:
    print('\n--- GNOME Classic without an Overview: the Applications menu ---')
    all_ok = True
    for label_str, de_maj_ver, values_dct in (
            ('3.28 to 40, panel-main-menu', '3', _BEFORE_41),
            ('41 to 44, the apps-menu schema', '43', _FROM_41),
            ('45, beside the Overview key Toshy sets', '45', _FROM_45)):
        all_ok &= _check(f'{label_str}: Alt-F1',
            _launcher(de_maj_ver, values_dct, [_NO_OVERVIEW], _CLASSIC_ENV) == _LIVE_ALT_F1)
    all_ok &= _check('a key changed by the user is used',
        _launcher('3', {**_BEFORE_41, _WM_MENU_KEY: "['<Super>F6', '<Alt>F1']"},
                    [_NO_OVERVIEW], _CLASSIC_ENV)
        == (STATUS_RESOLVED, 'Super-F6', SOURCE_LIVE_SETTINGS))
    all_ok &= _check('a key switched off by the user: DISABLED, no default',
        _launcher('43', {**_FROM_41, _APPS_MENU_KEY: '@as []'}, [_NO_OVERVIEW], _CLASSIC_ENV)
        == (STATUS_DISABLED, None, SOURCE_LIVE_SETTINGS))
    all_ok &= _check('session named by DESKTOP_SESSION alone',
        _launcher('3', _BEFORE_41, [_NO_OVERVIEW], {'DESKTOP_SESSION': 'gnome-classic'})
        == _LIVE_ALT_F1)
    all_ok &= _check('the first folder with a mode file decides',
        _launcher('3', _BEFORE_41, [None, _NO_OVERVIEW, _WITH_OVERVIEW], _CLASSIC_ENV)
        == _LIVE_ALT_F1)
    return all_ok


def test_sessions_with_overview() -> bool:
    print('\n--- GNOME sessions with an Overview: its key, as before ---')
    all_ok = _check('Classic 47, Overview back: the key Toshy sets',
        _launcher('47', _FROM_45, [_WITH_OVERVIEW], _CLASSIC_ENV)
        == (STATUS_RESOLVED, 'Shift-C-Space', SOURCE_LIVE_SETTINGS))
    for label_str, session_name in (('plain GNOME', 'GNOME'), ('Ubuntu', 'ubuntu:GNOME'),
                                    ('GNOME Flashback', 'GNOME-Flashback:GNOME')):
        all_ok &= _check(f'{label_str} with the Classic mode installed: Super-s',
            _launcher('3', _BEFORE_41, [_NO_OVERVIEW], {'XDG_CURRENT_DESKTOP': session_name,
                                                        'DESKTOP_SESSION': 'gnome-classic'})
            == _LIVE_SUPER_S)
    for label_str, mode_text in (('no mode file', None), ('empty mode file', ''),
                                    ('a list', '["hasOverview"]'), ('cut off', '{"hasOverview": fal'),
                                    ('a word for the value', '{"hasOverview": "false"}')):
        all_ok &= _check(f'Classic, {label_str}: Super-s',
            _launcher('3', _BEFORE_41, [mode_text], _CLASSIC_ENV) == _LIVE_SUPER_S)
    return all_ok


def test_kde_versions() -> bool:
    print('\n--- KDE 4 beside other versions ---')
    all_ok = True
    for de_maj_ver, expected_combo in (('4', 'Alt-F2'), (4, 'Alt-F2'), ('5', 'Alt-Space'),
                                        ('6', 'Alt-Space'), ('3', 'Alt-Space'), (None, 'Alt-Space'),
                                        ('kde_ver_check_err', 'Alt-Space')):
        all_ok &= _check(f'version {de_maj_ver!r}: {expected_combo}',
            _launcher(de_maj_ver, {}, desktop_env='kde')
            == (STATUS_RESOLVED, expected_combo, SOURCE_DEFAULTS_TABLE))
    return all_ok


def main():
    results_lst = [
        test_classic_without_overview(),
        test_sessions_with_overview(),
        test_kde_versions(),
    ]
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
