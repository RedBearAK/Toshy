#!/usr/bin/env python3
"""
tests/test_spotlight_mate_launcher.py

Focused tests for the launcher slot on MATE: the live read of Marco's
'panel-run-dialog' key (bound, disabled, schema missing) on Polo and on
plain MATE, the live mintMenu (Mint) and Brisk Menu (Ubuntu MATE)
hotkeys off Polo and Wayfire with their fall-through to the Run dialog
key, the Run dialog key under Wayfire on MATE, other desktops unaffected
by window manager and distro, and WINDOW_MGR and DISTRO_ID reaching the
resolver from the config globals.

The gsettings subprocess is replaced by a fake; the host's settings are
never read.
"""
__version__ = '20261201'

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
_fake_logger.warn = lambda *args, **kwargs: None
_fake_logger.VERBOSE = False
sys.modules['toshy_common.logger'] = _fake_logger

from toshy_common.env_context import EnvironmentContext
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
_MENU_SCHEMA_DCT = {
    'mint':     ('com.linuxmint.mintmenu', 'mintMenu hot-key'),
    'ubuntu':   ('com.solus-project.brisk-menu', 'Brisk Menu hot-key'),
}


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
        result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='mate',
                                                              WINDOW_MGR='polo')))
    all_ok &= _check("'<Alt>F2' resolves live to Alt-F2",
        result.status == STATUS_RESOLVED and result.combo == 'Alt-F2'
        and result.source == SOURCE_LIVE_SETTINGS)
    all_ok &= _check('source note names the Run dialog key',
        result.note == 'Marco panel-run-dialog (Run dialog)')
    all_ok &= _check('queried Marco panel-run-dialog',
        (_MARCO_SCHEMA, 'panel-run-dialog') in fake.queries_lst)

    with _FakeGsettings({(_MARCO_SCHEMA, 'panel-run-dialog'): "'<Super>space'"}):
        result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='MATE',
                                                              WINDOW_MGR='Polo')))
    all_ok &= _check("'<Super>space' resolves live to Super-Space (case-insensitive DE/WM)",
        result.status == STATUS_RESOLVED and result.combo == 'Super-Space'
        and result.source == SOURCE_LIVE_SETTINGS)

    print('\n--- Polo: bound panel-run-dialog ---')
    return all_ok


def test_polo_disabled() -> bool:
    with _FakeGsettings({(_MARCO_SCHEMA, 'panel-run-dialog'): "'disabled'"}):
        result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='mate',
                                                              WINDOW_MGR='polo')))
    all_ok = _check("'disabled' resolves DISABLED (no table fallback, no combo)",
        result.status == STATUS_DISABLED and result.combo is None
        and result.source == SOURCE_LIVE_SETTINGS)
    print('\n--- Polo: disabled panel-run-dialog ---')
    return all_ok


def test_polo_schema_missing() -> bool:
    with _FakeGsettings({}):
        result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='mate',
                                                              WINDOW_MGR='polo')))
    all_ok = _check("schema missing falls to the Run dialog default Alt-F2",
        result.status == STATUS_RESOLVED and result.combo == 'Alt-F2'
        and result.source == SOURCE_DEFAULTS_TABLE)
    print('\n--- Polo: schema or gsettings unavailable ---')
    return all_ok


# Plain MATE: any window manager but Polo, with distros that have no
# exception (absent, unknown, or one without a MATE menu rule).
_PLAIN_WINDOW_MGRS = (None, 'marco', 'wm_unidentified_by_logic')
_PLAIN_DISTROS = (None, '', 'none_detected', 'fedora', 'debian')


def test_plain_mate_bound() -> bool:
    all_ok = True
    bound_values_dct = {(_MARCO_SCHEMA, 'panel-run-dialog'): "'<Super>space'"}
    for window_mgr in _PLAIN_WINDOW_MGRS:
        for distro_id in _PLAIN_DISTROS:
            with _FakeGsettings(bound_values_dct) as fake:
                result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='mate',
                                                                      WINDOW_MGR=window_mgr,
                                                                      DISTRO_ID=distro_id)))
            all_ok &= _check(f"MATE wm {window_mgr!r} distro {distro_id!r}: live Super-Space",
                result.status == STATUS_RESOLVED and result.combo == 'Super-Space'
                and result.source == SOURCE_LIVE_SETTINGS
                and result.note == 'Marco panel-run-dialog (Run dialog)'
                and (_MARCO_SCHEMA, 'panel-run-dialog') in fake.queries_lst)
    with _FakeGsettings(bound_values_dct):
        result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='mate')))
    all_ok &= _check('MATE with no window_mgr or distro_id arguments: live Super-Space',
        result.combo == 'Super-Space' and result.source == SOURCE_LIVE_SETTINGS)
    print('\n--- plain MATE: bound panel-run-dialog ---')
    return all_ok


def test_plain_mate_schema_missing() -> bool:
    all_ok = True
    for window_mgr in _PLAIN_WINDOW_MGRS:
        with _FakeGsettings({}):
            result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='mate',
                                                                  WINDOW_MGR=window_mgr,
                                                                  DISTRO_ID='fedora')))
        all_ok &= _check(f"MATE wm {window_mgr!r}, schema missing: table Alt-F2",
            result.status == STATUS_RESOLVED and result.combo == 'Alt-F2'
            and result.source == SOURCE_DEFAULTS_TABLE)
    print('\n--- plain MATE: schema or gsettings unavailable ---')
    return all_ok


def test_plain_mate_disabled() -> bool:
    with _FakeGsettings({(_MARCO_SCHEMA, 'panel-run-dialog'): "'disabled'"}):
        result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='mate',
                                                              WINDOW_MGR='marco', DISTRO_ID=None)))
    all_ok = _check("plain MATE 'disabled' resolves DISABLED (no table fallback)",
        result.status == STATUS_DISABLED and result.combo is None
        and result.source == SOURCE_LIVE_SETTINGS)
    print('\n--- plain MATE: disabled panel-run-dialog ---')
    return all_ok


def test_distro_menu_bound_off_polo() -> bool:
    all_ok = True
    for window_mgr in _PLAIN_WINDOW_MGRS:
        for distro_id, menu_key in (('mint', 'mint'), ('Mint', 'mint'), ('ubuntu', 'ubuntu')):
            menu_schema, menu_note = _MENU_SCHEMA_DCT[menu_key]
            for raw_value, expected_combo in (("'Super_L'", 'Super'),
                                                ("'<Alt>space'", 'Alt-Space')):
                values_dct = {
                    (_MARCO_SCHEMA, 'panel-run-dialog'): "'<Super>space'",
                    (menu_schema, 'hot-key'): raw_value,
                }
                with _FakeGsettings(values_dct) as fake:
                    result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='mate',
                                                                          WINDOW_MGR=window_mgr,
                                                                          DISTRO_ID=distro_id)))
                all_ok &= _check(f"MATE wm {window_mgr!r} distro {distro_id!r} "
                                    f"hot-key {raw_value}: live {expected_combo}",
                    result.status == STATUS_RESOLVED and result.combo == expected_combo
                    and result.source == SOURCE_LIVE_SETTINGS
                    and result.note == menu_note and result.raw == raw_value.strip("'")
                    and (menu_schema, 'hot-key') in fake.queries_lst)
    print('\n--- MATE off Polo: Mint and Ubuntu menu hotkeys bound ---')
    return all_ok


def test_distro_menu_unresolved_off_polo() -> bool:
    all_ok = True
    for distro_id in ('mint', 'ubuntu'):
        menu_schema, _menu_note = _MENU_SCHEMA_DCT[distro_id]
        run_dialog_dct = {(_MARCO_SCHEMA, 'panel-run-dialog'): "'<Super>space'"}
        cases_lst = [
            ('menu schema missing, Run dialog bound', run_dialog_dct,
                'Super-Space', SOURCE_LIVE_SETTINGS),
            ('menu and Marco schemas missing', {}, 'Alt-F2', SOURCE_DEFAULTS_TABLE),
            ('menu hot-key empty, Run dialog bound',
                {**run_dialog_dct, (menu_schema, 'hot-key'): "''"},
                'Super-Space', SOURCE_LIVE_SETTINGS),
            ('menu hot-key empty, Marco schema missing',
                {(menu_schema, 'hot-key'): "''"}, 'Alt-F2', SOURCE_DEFAULTS_TABLE),
            ("menu hot-key 'disabled', Run dialog bound",
                {**run_dialog_dct, (menu_schema, 'hot-key'): "'disabled'"},
                'Super-Space', SOURCE_LIVE_SETTINGS),
            ('menu hot-key unparseable, Run dialog bound',
                {**run_dialog_dct, (menu_schema, 'hot-key'): "'<Hyper>space'"},
                'Super-Space', SOURCE_LIVE_SETTINGS),
        ]
        for label_str, values_dct, expected_combo, expected_source in cases_lst:
            with _FakeGsettings(values_dct) as fake:
                result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='mate',
                                                                      WINDOW_MGR='marco',
                                                                      DISTRO_ID=distro_id)))
            all_ok &= _check(f"{distro_id!r}, {label_str}: {expected_combo}",
                result.status == STATUS_RESOLVED and result.combo == expected_combo
                and result.source == expected_source
                and (menu_schema, 'hot-key') in fake.queries_lst)
        with _FakeGsettings({(_MARCO_SCHEMA, 'panel-run-dialog'): "'disabled'",
                                (menu_schema, 'hot-key'): "''"}):
            result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='mate',
                                                                  WINDOW_MGR='marco',
                                                                  DISTRO_ID=distro_id)))
        all_ok &= _check(f"{distro_id!r}, menu hot-key empty and Run dialog 'disabled': DISABLED",
            result.status == STATUS_DISABLED and result.combo is None)
    print('\n--- MATE off Polo: menu hotkey unresolved, Run dialog key applies ---')
    return all_ok


def test_distro_exceptions_ignored_on_polo() -> bool:
    all_ok = True
    for distro_id in ('mint', 'ubuntu'):
        with _FakeGsettings({(_MARCO_SCHEMA, 'panel-run-dialog'): "'<Super>space'"}):
            result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='mate',
                                                                  WINDOW_MGR='polo',
                                                                  DISTRO_ID=distro_id)))
        all_ok &= _check(f"Polo on {distro_id!r}: live Run dialog key Super-Space",
            result.combo == 'Super-Space' and result.source == SOURCE_LIVE_SETTINGS)
        with _FakeGsettings({}):
            result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='mate',
                                                                  WINDOW_MGR='polo',
                                                                  DISTRO_ID=distro_id)))
        all_ok &= _check(f"Polo on {distro_id!r}, schema missing: table Alt-F2",
            result.combo == 'Alt-F2' and result.source == SOURCE_DEFAULTS_TABLE)
        menu_schema, _menu_note = _MENU_SCHEMA_DCT[distro_id]
        with _FakeGsettings({(_MARCO_SCHEMA, 'panel-run-dialog'): "'<Super>space'",
                                (menu_schema, 'hot-key'): "'<Alt>space'"}) as fake:
            result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='mate',
                                                                  WINDOW_MGR='polo',
                                                                  DISTRO_ID=distro_id)))
        all_ok &= _check(f"Polo on {distro_id!r}, menu hot-key bound: Run dialog key, "
                            f"menu schema not queried",
            result.combo == 'Super-Space' and result.source == SOURCE_LIVE_SETTINGS
            and all(query[0] != menu_schema for query in fake.queries_lst))
    print('\n--- MATE on Polo: distro menu hotkeys do not apply ---')
    return all_ok


def test_distro_exceptions_ignored_on_wayfire() -> bool:
    """MATE on Wayfire: the X11 menu applets cannot grab a key, so the Run
    dialog key applies as on plain MATE, and the menu schema is not read."""
    all_ok = True
    run_dialog_dct = {(_MARCO_SCHEMA, 'panel-run-dialog'): "'<Super>space'"}
    for window_mgr in ('wayfire', 'Wayfire'):
        for distro_id in ('mint', 'ubuntu'):
            menu_schema, _menu_note = _MENU_SCHEMA_DCT[distro_id]
            with _FakeGsettings({**run_dialog_dct,
                                    (menu_schema, 'hot-key'): "'<Alt>space'"}) as fake:
                result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='mate',
                                                                      WINDOW_MGR=window_mgr,
                                                                      DISTRO_ID=distro_id)))
            all_ok &= _check(f"{window_mgr!r} on {distro_id!r}, menu hot-key bound: live Run "
                                f"dialog key, menu schema not queried",
                result.status == STATUS_RESOLVED and result.combo == 'Super-Space'
                and result.source == SOURCE_LIVE_SETTINGS
                and result.note == 'Marco panel-run-dialog (Run dialog)'
                and all(query[0] != menu_schema for query in fake.queries_lst))
            with _FakeGsettings({(menu_schema, 'hot-key'): "'<Alt>space'"}):
                result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='mate',
                                                                      WINDOW_MGR=window_mgr,
                                                                      DISTRO_ID=distro_id)))
            all_ok &= _check(f"{window_mgr!r} on {distro_id!r}, Marco schema missing: table Alt-F2",
                result.combo == 'Alt-F2' and result.source == SOURCE_DEFAULTS_TABLE)
        with _FakeGsettings(run_dialog_dct):
            result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='mate',
                                                                  WINDOW_MGR=window_mgr,
                                                                  DISTRO_ID='fedora')))
        all_ok &= _check(f"{window_mgr!r} on 'fedora': live Run dialog key Super-Space",
            result.combo == 'Super-Space' and result.source == SOURCE_LIVE_SETTINGS)

    api = _FakeAPI()
    with _FakeGsettings({**run_dialog_dct, ('com.linuxmint.mintmenu', 'hot-key'): "'Super_L'"}):
        setup_spotlight_input_keymaps(api.namespace(WINDOW_MGR='wayfire', DISTRO_ID='mint'))
    all_ok &= _check('WINDOW_MGR wayfire and DISTRO_ID mint in globals: Cmd+Space emits the '
                        'live Run dialog key',
        _default_launcher_action(api) == [('IEF2NT',), ('COMBO', 'Super-Space')])
    print('\n--- MATE on Wayfire: distro menu hotkeys do not apply ---')
    return all_ok


def test_other_desktops_ignore_window_mgr_and_distro() -> bool:
    all_ok = True
    with _FakeGsettings({}):
        plain_result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='miracle-wm')))
        polo_result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='miracle-wm',
                                                                   WINDOW_MGR='polo')))
        mint_result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='miracle-wm',
                                                                   WINDOW_MGR='marco',
                                                                   DISTRO_ID='mint')))
        ubuntu_result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='miracle-wm',
                                                                     DISTRO_ID='ubuntu')))
    all_ok &= _check('miracle-wm launcher unchanged by window_mgr and distro_id (Super-d)',
        _fields(plain_result) == _fields(polo_result) == _fields(mint_result)
        == _fields(ubuntu_result) and polo_result.combo == 'Super-d')

    gnome_values_dct = {
        ('org.gnome.shell.keybindings', 'toggle-overview'): "['<Shift><Control>space']",
        (_MARCO_SCHEMA, 'panel-run-dialog'): "'<Alt>F2'",
    }
    with _FakeGsettings(gnome_values_dct) as fake:
        plain_result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='gnome',
                                                                    DE_MAJ_VER='47')))
        polo_result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='gnome',
                                                                   DE_MAJ_VER='47',
                                                                   WINDOW_MGR='polo')))
        mint_result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='gnome',
                                                                   DE_MAJ_VER='47',
                                                                   DISTRO_ID='mint')))
        ubuntu_result = _launcher(resolve_outputs(EnvironmentContext(DESKTOP_ENV='gnome',
                                                                     DE_MAJ_VER='47',
                                                                     WINDOW_MGR='marco',
                                                                     DISTRO_ID='ubuntu')))
    all_ok &= _check('gnome launcher unchanged by window_mgr and distro_id',
        _fields(plain_result) == _fields(polo_result) == _fields(mint_result)
        == _fields(ubuntu_result) and polo_result.combo == 'Shift-C-Space'
        and polo_result.source == SOURCE_LIVE_SETTINGS)
    all_ok &= _check('gnome never queries Marco panel-run-dialog',
        (_MARCO_SCHEMA, 'panel-run-dialog') not in fake.queries_lst)
    print('\n--- other desktops ignore window manager and distro ---')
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


def test_environment_from_config_globals() -> bool:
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
    all_ok &= _check('WINDOW_MGR absent from globals: plain MATE emits the live Run dialog key',
        _default_launcher_action(api) == [('IEF2NT',), ('COMBO', 'Super-Space')])

    fake_key = types.SimpleNamespace(LEFT_META='META_TAP', RIGHT_META='RIGHT_META_TAP')
    for distro_id in ('mint', 'ubuntu'):
        menu_schema, _menu_note = _MENU_SCHEMA_DCT[distro_id]
        for raw_value, expected_action in (
                ("'Super_L'", [('IEF2NT',), 'META_TAP']),
                ("'Super_R'", [('IEF2NT',), 'RIGHT_META_TAP']),
                ("'<Alt>space'", [('IEF2NT',), ('COMBO', 'Alt-Space')])):
            api = _FakeAPI()
            with _FakeGsettings({**bound_values_dct, (menu_schema, 'hot-key'): raw_value}):
                setup_spotlight_input_keymaps(api.namespace(
                    WINDOW_MGR='marco', DISTRO_ID=distro_id, Key=fake_key))
            all_ok &= _check(f"DISTRO_ID {distro_id} in globals, hot-key {raw_value}: "
                                f"Cmd+Space emits {expected_action[1]!r}",
                _default_launcher_action(api) == expected_action)

        api = _FakeAPI()
        with _FakeGsettings(bound_values_dct):
            setup_spotlight_input_keymaps(api.namespace(WINDOW_MGR='marco', DISTRO_ID=distro_id))
        all_ok &= _check(f"DISTRO_ID {distro_id} in globals, menu schema missing: "
                            f"Cmd+Space emits the live Run dialog key",
            _default_launcher_action(api) == [('IEF2NT',), ('COMBO', 'Super-Space')])

    api = _FakeAPI()
    with _FakeGsettings({**bound_values_dct,
                            ('com.linuxmint.mintmenu', 'hot-key'): "'Super_L'"}):
        setup_spotlight_input_keymaps(api.namespace(WINDOW_MGR='polo', DISTRO_ID='mint'))
    all_ok &= _check('WINDOW_MGR polo and DISTRO_ID mint: Cmd+Space emits the live Run dialog key',
        _default_launcher_action(api) == [('IEF2NT',), ('COMBO', 'Super-Space')])

    print('\n--- WINDOW_MGR and DISTRO_ID from the config globals ---')
    return all_ok


def main():
    results_lst = [
        test_polo_bound_values(),
        test_polo_disabled(),
        test_polo_schema_missing(),
        test_plain_mate_bound(),
        test_plain_mate_schema_missing(),
        test_plain_mate_disabled(),
        test_distro_menu_bound_off_polo(),
        test_distro_menu_unresolved_off_polo(),
        test_distro_exceptions_ignored_on_polo(),
        test_distro_exceptions_ignored_on_wayfire(),
        test_other_desktops_ignore_window_mgr_and_distro(),
        test_environment_from_config_globals(),
    ]
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
