#!/usr/bin/env python3
"""
tests/test_desktop_shortcut_tables.py

Focused tests for desktops whose launcher or screenshot shortcuts come
from the static default tables: what each slot resolves to, and what the
macOS-shape screenshot inputs then emit.

No live settings are read; a fake replaces the gsettings subprocess
where a desktop has a reader, and bindings count as unreadable.
"""
__version__ = '20261225'

import os
import sys
import types

from contextlib import contextmanager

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
from toshy_common.screenshots import resolve_outputs as resolve_screenshots
from toshy_common.screenshots import setup_screenshot_keymaps, sshot_readers
from toshy_common.screenshots.sshot_defaults import SLOT_NAMES
from toshy_common.shortcut_detect import sc_det_gsettings
from toshy_common.spotlight_input import SLOT_LAUNCHER_UI
from toshy_common.spotlight_input import resolve_outputs as resolve_launcher
from toshy_common.spotlight_input import spli_readers


def _check(label_str: str, ok: bool) -> bool:
    print(f'  [{"PASS" if ok else "FAIL"}] {label_str}')
    return ok


@contextmanager
def _unreadable_bindings():
    """Answer for the binding readers, which would ask the host's compositor."""
    saved_dct = dict(spli_readers._WM_BIND_READERS_DCT)
    saved_niri_fn = sshot_readers.read_niri_binds
    spli_readers._WM_BIND_READERS_DCT.update({name: lambda: None for name in saved_dct})
    sshot_readers.read_niri_binds = lambda: None
    try:
        yield
    finally:
        spli_readers._WM_BIND_READERS_DCT.update(saved_dct)
        sshot_readers.read_niri_binds = saved_niri_fn


def _screenshot_combos(desktop_env: str) -> 'list[str | None]':
    """Resolved combos in SLOT_NAMES order: fullscreen, area and window
    (file then clipboard for each), then the interactive UI."""
    with _unreadable_bindings():
        results_dct = resolve_screenshots(EnvironmentContext(DESKTOP_ENV=desktop_env))
    return [results_dct[slot_name].combo for slot_name in SLOT_NAMES]


def _launcher_combo(desktop_env: str) -> 'str | None':
    with _unreadable_bindings():
        results_dct = resolve_launcher(EnvironmentContext(DESKTOP_ENV=desktop_env))
    return results_dct[SLOT_LAUNCHER_UI].combo


def _screenshot_mappings(desktop_env: str) -> dict:
    """Input combo -> output, over all keymaps the builder registers."""
    merged_dct = {}
    api_dct = {
        'keymap':       lambda name_str, mappings_dct, when=None: merged_dct.update(mappings_dct),
        'C':            lambda combo_str: combo_str,
        'immediately':  'immediately',
        'sleep':        lambda sec: ('SLEEP', sec),
        'DESKTOP_ENV':  desktop_env,
    }
    with _unreadable_bindings():
        setup_screenshot_keymaps(api_dct)
    return merged_dct


def test_deepin_screenshots() -> bool:
    print('\n--- Deepin / DDE screenshots ---')
    all_ok = True
    for desktop_env in ('dde', 'deepin'):
        all_ok &= _check(f'{desktop_env!r}: clipboard slots mirror the file slots',
            _screenshot_combos(desktop_env) == [
                'Print', 'Print', 'C-Alt-A', 'C-Alt-A', 'Alt-Print', 'Alt-Print', 'C-Alt-A'])
        area_dct = _screenshot_mappings(desktop_env)['Shift-RC-4']
        all_ok &= _check(f'{desktop_env!r}: Space closes the area overlay, then takes a window',
            area_dct['immediately'] == 'C-Alt-A'
            and area_dct['Space'][0] == 'Esc' and area_dct['Space'][-1] == 'Alt-Print')
    return all_ok


def test_niri_launcher_and_screenshots() -> bool:
    print('\n--- niri launcher and screenshots ---')
    all_ok = _check('launcher is Super-d', _launcher_combo('niri') == 'Super-d')
    all_ok &= _check('clipboard slots mirror the file slots',
        _screenshot_combos('niri') == [
            'C-Print', 'C-Print', 'Print', 'Print', 'Alt-Print', 'Alt-Print', 'Print'])
    area_dct = _screenshot_mappings('niri')['Shift-RC-4']
    all_ok &= _check('Space closes the screenshot UI, then takes a window',
        area_dct['immediately'] == 'Print'
        and area_dct['Space'][0] == 'Esc' and area_dct['Space'][-1] == 'Alt-Print')
    return all_ok


def test_lxqt_screenshots() -> bool:
    print('\n--- LXQt screenshots ---')
    all_ok = _check('only the fullscreen slots have a key',
        _screenshot_combos('lxqt') == ['Print', 'Print', None, None, None, None, None])
    mappings_dct = _screenshot_mappings('lxqt')
    all_ok &= _check('area inputs run ScreenGrab in region mode',
        all(getattr(mappings_dct[input_combo], 'cmd_candidates_lst', None) == [['screengrab', '-r']]
            for input_combo in ('Shift-RC-4', 'Shift-Super-RC-4', 'Shift-LC-RC-4')))
    return all_ok


def test_pantheon_interactive_screenshot() -> bool:
    print('\n--- Pantheon interactive screenshot key ---')
    generic_lst = ['Print', 'C-Print', 'Shift-Print', 'Shift-C-Print', 'Alt-Print', 'C-Alt-Print']
    all_ok = True
    saved_get = sc_det_gsettings.gsettings_get
    for label_str, raw_value, expected_combo in (
            ('default', "['<Super>Print']", 'Super-Print'),
            ('changed by the user', "['<Control><Super>s', 'Print']", 'C-Super-s'),
            ('unbound', '@as []', None),
            ('empty string', "['']", None),
            ('unknown key name', "['<Super>NoSuchKey']", None),
            ('key missing (gala 8.0.0)', None, None)):
        sc_det_gsettings.gsettings_get = lambda schema_str, key_str: (
            raw_value if (schema_str, key_str) == (
                'io.elementary.desktop.wm.keybindings', 'interactive-screenshot') else None)
        try:
            combos_lst = _screenshot_combos('pantheon')
        finally:
            sc_det_gsettings.gsettings_get = saved_get
        all_ok &= _check(f'{label_str}: {expected_combo}, the other slots unchanged',
            combos_lst == generic_lst + [expected_combo])
    return all_ok


def test_tiling_window_manager_launchers() -> bool:
    print('\n--- i3 and qtile launchers ---')
    return _check('i3 is Super-d, qtile is Super-r',
        (_launcher_combo('i3'), _launcher_combo('qtile')) == ('Super-d', 'Super-r'))


def main():
    results_lst = [
        test_deepin_screenshots(),
        test_niri_launcher_and_screenshots(),
        test_lxqt_screenshots(),
        test_pantheon_interactive_screenshot(),
        test_tiling_window_manager_launchers(),
    ]
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
