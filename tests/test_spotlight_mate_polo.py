#!/usr/bin/env python3
"""
tests/test_spotlight_mate_polo.py

Focused tests for the launcher slot on MATE with the Polo compositor:
the live read of Marco's 'panel-run-dialog' key (bound, disabled,
schema missing), plain MATE keeping its table entry, other desktops
unaffected by a window manager, and WINDOW_MGR reaching the resolver
from the config globals.

The gsettings subprocess is replaced by a fake; the host's settings are
never read.
"""
__version__ = '20261129'

import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

# Stub sibling deps BEFORE package imports (proc_launcher pulls the
# xwaykeyz logger; logger not needed in isolated tests).
_fake_proc_launcher = types.ModuleType('toshy_common.proc_launcher')
_fake_proc_launcher.launch_detached = lambda args, **kwargs: False
sys.modules['toshy_common.proc_launcher'] = _fake_proc_launcher
_fake_logger = types.ModuleType('toshy_common.logger')
_fake_logger.debug = lambda *args, **kwargs: None
_fake_logger.error = lambda *args, **kwargs: None
_fake_logger.VERBOSE = False
sys.modules['toshy_common.logger'] = _fake_logger

from toshy_common.shortcut_detect import sc_det_gsettings
from toshy_common.shortcut_detect.sc_det_result import (
    SOURCE_DEFAULTS_TABLE,
    SOURCE_LIVE_SETTINGS,
    STATUS_DISABLED,
    STATUS_RESOLVED,
)
from toshy_common.spotlight_input import spli_readers
from toshy_common.spotlight_input.spli_defaults import SLOT_LAUNCHER_UI
from toshy_common.spotlight_input.spli_keymaps import setup_spotlight_input_keymaps
from toshy_common.spotlight_input.spli_resolver import resolve_outputs


_MARCO_SCHEMA = 'org.mate.Marco.global-keybindings'


def _check(label_str: str, ok: bool) -> bool:
    print(f'  [{"PASS" if ok else "FAIL"}] {label_str}')
    return ok


class _FakeGsettings:
    """Replaces gsettings_get in both modules that hold a reference to it.
    values_dct maps (schema, key) -> raw 'gsettings get' output; a missing
    entry behaves like a missing schema/key (None). Records every query."""

    def __init__(self, values_dct):
        self.values_dct = values_dct
        self.queries_lst = []
        self._saved_lst = []

    def _get(self, schema_str, key_str):
        self.queries_lst.append((schema_str, key_str))
        return self.values_dct.get((schema_str, key_str))

    def __enter__(self):
        for module in (sc_det_gsettings, spli_readers):
            self._saved_lst.append((module, module.gsettings_get))
            module.gsettings_get = self._get
        return self

    def __exit__(self, *exc_info):
        for module, original_fn in self._saved_lst:
            module.gsettings_get = original_fn
        return False


def _launcher(results_dct):
    return results_dct[SLOT_LAUNCHER_UI]


def _fields(result):
    return (result.status, result.combo, result.source, result.raw, result.note)


def test_polo_bound_values() -> bool:
    all_ok = True
    with _FakeGsettings({(_MARCO_SCHEMA, 'panel-run-dialog'): "'<Alt>F2'"}) as fake:
        result = _launcher(resolve_outputs('mate', None, window_mgr='polo'))
    all_ok &= _check("'<Alt>F2' resolves live to Alt-F2",
        result.status == STATUS_RESOLVED and result.combo == 'Alt-F2'
        and result.source == SOURCE_LIVE_SETTINGS)
    all_ok &= _check('source note names the Run dialog key',
        result.note == 'Marco panel-run-dialog (Polo Run dialog)')
    all_ok &= _check('queried Marco panel-run-dialog',
        (_MARCO_SCHEMA, 'panel-run-dialog') in fake.queries_lst)

    with _FakeGsettings({(_MARCO_SCHEMA, 'panel-run-dialog'): "'<Super>space'"}):
        result = _launcher(resolve_outputs('MATE', None, window_mgr='Polo'))
    all_ok &= _check("'<Super>space' resolves live to Super-Space (case-insensitive DE/WM)",
        result.status == STATUS_RESOLVED and result.combo == 'Super-Space'
        and result.source == SOURCE_LIVE_SETTINGS)

    print('\n--- Polo: bound panel-run-dialog ---')
    return all_ok


def test_polo_disabled() -> bool:
    with _FakeGsettings({(_MARCO_SCHEMA, 'panel-run-dialog'): "'disabled'"}):
        result = _launcher(resolve_outputs('mate', None, window_mgr='polo'))
    all_ok = _check("'disabled' resolves DISABLED (no table fallback, no combo)",
        result.status == STATUS_DISABLED and result.combo is None
        and result.source == SOURCE_LIVE_SETTINGS)
    print('\n--- Polo: disabled panel-run-dialog ---')
    return all_ok


def test_polo_schema_missing() -> bool:
    with _FakeGsettings({}):
        result = _launcher(resolve_outputs('mate', None, window_mgr='polo'))
    all_ok = _check("schema missing falls to Polo's built-in default Alt-F2",
        result.status == STATUS_RESOLVED and result.combo == 'Alt-F2'
        and result.source == SOURCE_DEFAULTS_TABLE)
    print('\n--- Polo: schema or gsettings unavailable ---')
    return all_ok


def test_mate_without_polo() -> bool:
    all_ok = True
    bound_values_dct = {(_MARCO_SCHEMA, 'panel-run-dialog'): "'<Super>space'"}
    for window_mgr in (None, 'marco', 'keymissing'):
        with _FakeGsettings(bound_values_dct) as fake:
            result = _launcher(resolve_outputs('mate', None, window_mgr=window_mgr))
        all_ok &= _check(f"MATE with window_mgr {window_mgr!r} keeps table Alt-Space",
            result.status == STATUS_RESOLVED and result.combo == 'Alt-Space'
            and result.source == SOURCE_DEFAULTS_TABLE)
        all_ok &= _check(f"MATE with window_mgr {window_mgr!r} reads no gsettings",
            fake.queries_lst == [])
    print('\n--- MATE without Polo ---')
    return all_ok


def test_other_desktops_ignore_window_mgr() -> bool:
    all_ok = True
    with _FakeGsettings({}):
        plain_result = _launcher(resolve_outputs('sway', None))
        polo_result = _launcher(resolve_outputs('sway', None, window_mgr='polo'))
    all_ok &= _check('sway launcher unchanged by window_mgr (Super-d)',
        _fields(plain_result) == _fields(polo_result) and polo_result.combo == 'Super-d')

    gnome_values_dct = {
        ('org.gnome.shell.keybindings', 'toggle-overview'): "['<Shift><Control>space']",
        (_MARCO_SCHEMA, 'panel-run-dialog'): "'<Alt>F2'",
    }
    with _FakeGsettings(gnome_values_dct) as fake:
        plain_result = _launcher(resolve_outputs('gnome', '47'))
        polo_result = _launcher(resolve_outputs('gnome', '47', window_mgr='polo'))
    all_ok &= _check('gnome launcher unchanged by window_mgr',
        _fields(plain_result) == _fields(polo_result) and polo_result.combo == 'Shift-C-Space')
    all_ok &= _check('gnome never queries Marco panel-run-dialog',
        (_MARCO_SCHEMA, 'panel-run-dialog') not in fake.queries_lst)
    print('\n--- other desktops ignore the window manager ---')
    return all_ok


class _FakeAPI:

    def __init__(self):
        self.registered_lst = []
        self.cnfg = types.SimpleNamespace(swap_spotlight_and_input=False)

    def namespace(self, **extra_dct) -> dict:
        ns_dct = {
            'keymap':       self._keymap,
            'C':            lambda combo_str: ('COMBO', combo_str),
            'iEF2NT':       lambda: ('IEF2NT',),
            'bind':         ('BIND',),
            'cnfg':         self.cnfg,
            'DESKTOP_ENV':  'mate',
            'DE_MAJ_VER':   '1',
        }
        ns_dct.update(extra_dct)
        return ns_dct

    def _keymap(self, name_str, mappings_dct, when=None):
        record_dct = {'name': name_str, 'mappings': mappings_dct, 'when': when}
        self.registered_lst.append(record_dct)
        return record_dct


def _default_launcher_action(api):
    default_rec = next(r for r in api.registered_lst if 'default' in r['name'])
    return default_rec['mappings'].get(('COMBO', 'RC-Space'))


def test_window_mgr_from_config_globals() -> bool:
    all_ok = True
    bound_values_dct = {(_MARCO_SCHEMA, 'panel-run-dialog'): "'<Super>space'"}

    api = _FakeAPI()
    with _FakeGsettings(bound_values_dct):
        setup_spotlight_input_keymaps(api.namespace(WINDOW_MGR='polo'))
    all_ok &= _check('WINDOW_MGR polo in globals: Cmd+Space emits the live Run dialog key',
        _default_launcher_action(api) == [('IEF2NT',), ('COMBO', 'Super-Space')])

    api = _FakeAPI()
    with _FakeGsettings(bound_values_dct):
        setup_spotlight_input_keymaps(api.namespace())
    all_ok &= _check('WINDOW_MGR absent from globals: MATE keeps Alt-Space',
        _default_launcher_action(api) == [('IEF2NT',), ('COMBO', 'Alt-Space')])

    print('\n--- WINDOW_MGR from the config globals ---')
    return all_ok


def main():
    results_lst = [
        test_polo_bound_values(),
        test_polo_disabled(),
        test_polo_schema_missing(),
        test_mate_without_polo(),
        test_other_desktops_ignore_window_mgr(),
        test_window_mgr_from_config_globals(),
    ]
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
