#!/usr/bin/env python3
"""
tests/test_settings_table.py

The PREFERENCES table in settings_class.py: the default of each preference, the text it is stored
as, and what is made of the text in the database, texts of no use included. The expected texts are
written out here, because the databases of earlier versions hold them.
"""
__version__ = '20261228'

import os
import ast
import sys
import types
import sqlite3

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

if SHIPPED_DIR not in sys.path:
    sys.path.insert(0, SHIPPED_DIR)
from toshy_common import settings_class                 # noqa: E402
from toshy_common.overlay_context import OverlayFlag    # noqa: E402
from toshy_common.preference_items import KBTYPE_GROUP  # noqa: E402
from toshy_common.settings_class import Settings        # noqa: E402

DEFAULT_ROWS = {
    'autoload_tray_icon':           'True',
    'autostart_config_nonsystemd':  'True',
    'start_splash':                 'True',
    'gui_dark_theme':               'True',
    'gui_theme_mode':               'auto',
    'override_kbtype':              'Auto-Adapt',
    'overlay_mask':                 '255',
    'optspec_layout':               'Disabled',
    'forced_numpad':                'True',
    'altgr_on_menu_key':            'True',
    'media_arrows_fix':             'False',
    'multi_lang':                   'False',
    'capslock_mode':                'caps_is_caps',
    'Enter2Ent_Cmd':                'False',
    'l_cmd_is_sup_and_cmd':         'False',
    'l_opt_is_sup_and_opt':         'False',
    'ST3_in_VSCode':                'False',
    'swap_spotlight_and_input':     'False',
}
YES_NO_NAMES = [name for name, text in DEFAULT_ROWS.items() if text in ('True', 'False')]
FIXED_LISTS = {
    'gui_theme_mode':   ('light', 'dark', 'auto'),
    'override_kbtype':  ('Apple', 'Chromebook', 'IBM', 'Windows', 'Auto-Adapt'),
    'optspec_layout':   ('US', 'ABC', 'Disabled'),
    'capslock_mode':    ('caps_is_cmd', 'caps_is_caps_and_cmd', 'caps_is_esc_and_cmd', 'caps_is_esc_and_lctrl',
                         'caps_is_esc_and_lctrl_role_swap', 'caps_is_lctrl_role_swap', 'caps_is_caps'),
}


def _rows(cnfg):
    with sqlite3.connect(cnfg.prefs_db_file_path) as cnxn:
        return dict(cnxn.execute('SELECT name, value FROM config_preferences'))


def _store(cnfg, name, text):
    """What another program, an earlier version or an accident leaves in the database"""
    with sqlite3.connect(cnfg.prefs_db_file_path) as cnxn:
        assert cnxn.execute('UPDATE config_preferences SET value = ? WHERE name = ?', (text, name)).rowcount == 1


@pytest.fixture
def reported(monkeypatch):
    messages = []
    monkeypatch.setattr(settings_class, 'error', lambda message, *args, **kwargs: messages.append(message))
    return messages


def test_defaults(tmp_path, reported):
    cnfg = Settings(str(tmp_path))
    assert _rows(cnfg) == DEFAULT_ROWS
    for name in YES_NO_NAMES:
        assert getattr(cnfg, name) is (DEFAULT_ROWS[name] == 'True'), name
    for name in FIXED_LISTS:
        assert getattr(cnfg, name) == DEFAULT_ROWS[name]
    assert cnfg.overlay_mask == 255 and isinstance(cnfg.overlay_mask, OverlayFlag)
    assert not reported


@pytest.mark.parametrize('name', YES_NO_NAMES)
def test_yes_or_no(tmp_path, reported, name):
    cnfg = Settings(str(tmp_path))
    for text, value in (('False', False), ('True', True), ('nonsense', False), ('tRUE', True), ('', False), ('1', False)):
        _store(cnfg, name, text)
        cnfg.load_settings()
        assert getattr(cnfg, name) is value, text
    for value in (True, False, True):
        setattr(cnfg, name, value)
        cnfg.save_settings()
        assert _rows(cnfg) == {**DEFAULT_ROWS, name: str(value)}
    assert not reported


@pytest.mark.parametrize('name', FIXED_LISTS)
def test_fixed_list(tmp_path, reported, name):
    cnfg = Settings(str(tmp_path))
    for value in FIXED_LISTS[name]:
        setattr(cnfg, name, value)
        cnfg.save_settings()
        assert _rows(cnfg) == {**DEFAULT_ROWS, name: value}
        assert getattr(Settings(str(tmp_path)), name) == value
    assert not reported


def test_overlay_mask(tmp_path, reported):
    cnfg = Settings(str(tmp_path))
    for mask in (OverlayFlag.TERMINAL_ERGO, OverlayFlag.USER_FLAG_C | OverlayFlag.BROWSER_SHORTCUTS, OverlayFlag(0)):
        cnfg.overlay_mask = mask
        cnfg.save_settings()
        assert _rows(cnfg) == {**DEFAULT_ROWS, 'overlay_mask': str(int(mask))}
        assert Settings(str(tmp_path)).overlay_mask == mask
    assert not reported


@pytest.mark.parametrize('name, text', [
    ('gui_theme_mode', 'Dark'), ('gui_theme_mode', ''), ('override_kbtype', 'Toaster'), ('optspec_layout', 'us'),
    ('capslock_mode', 'caps_is_nonsense'), ('overlay_mask', '25x'), ('overlay_mask', ''), ('overlay_mask', '12.5'),
    ('overlay_mask', None), ('multi_lang', None), ('optspec_layout', None)])
def test_text_of_no_use(tmp_path, reported, name, text):
    """Reported and replaced by the default, and the rest is loaded as ever"""
    cnfg, heard = Settings(str(tmp_path)), []
    cnfg.add_listener(lambda: heard.append('load'))
    default = getattr(cnfg, name)
    for other_name, value in (('gui_theme_mode', 'light'), ('override_kbtype', 'IBM'), ('optspec_layout', 'ABC'),
                              ('capslock_mode', 'caps_is_cmd'), ('overlay_mask', OverlayFlag.TERMINAL_ERGO),
                              ('multi_lang', True)):
        setattr(cnfg, other_name, value)
    cnfg.save_settings()
    _store(cnfg, name, text)
    _store(cnfg, 'swap_spotlight_and_input', 'True')        # the last row
    heard.clear()
    cnfg.load_settings()
    assert getattr(cnfg, name) == default
    assert cnfg.swap_spotlight_and_input is True and heard == ['load']
    assert reported == [f"Unknown {name} '{text}' in prefs DB, using default '{DEFAULT_ROWS[name]}'"]
    assert _rows(cnfg)[name] == text, 'loading stores nothing'
    cnfg.save_settings()
    assert _rows(cnfg)[name] == DEFAULT_ROWS[name]


def test_missing_row_changes_nothing(tmp_path, reported):
    """The database of an earlier version, when another program saves to it"""
    cnfg = Settings(str(tmp_path))
    cnfg.multi_lang, cnfg.gui_theme_mode, cnfg.overlay_mask = True, 'dark', OverlayFlag.TERMINAL_ERGO
    with sqlite3.connect(cnfg.prefs_db_file_path) as cnxn:
        cnxn.execute("DELETE FROM config_preferences WHERE name IN ('multi_lang', 'gui_theme_mode', 'overlay_mask')")
    cnfg.load_settings()
    assert (cnfg.multi_lang, cnfg.gui_theme_mode, cnfg.overlay_mask) == (True, 'dark', OverlayFlag.TERMINAL_ERGO)
    assert not reported


@pytest.mark.parametrize('config_name', ['toshy_config.py', 'toshy_config_barebones.py'])
def test_forced_keyboard_type_stays_as_its_help_says(tmp_path, config_name):
    """Each start of the keymapper reads the stored type, and uses it instead of the user's own list"""
    help_text = ' '.join(KBTYPE_GROUP.help_text.split())
    assert 'saved and stays in effect, also after a restart' in help_text, help_text
    with open(os.path.join(SHIPPED_DIR, 'default-toshy-config', config_name), encoding='utf-8') as config_file:
        tree = ast.parse(config_file.read(), config_name)
    picked = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'getKBtype']
    code = compile(ast.Module(body=picked, type_ignores=[]), config_name, 'exec')

    def type_after_a_restart():
        scope = {'KeyContext': None, 'debug': lambda *args: None, 'KBTYPE': None, 'kbtype_cache_dct': {},
                    'kbds_UserCustom_dct_cf': {'obscure board': 'Chromebook'}, 'cnfg': Settings(str(tmp_path))}
        exec(code, scope)
        scope['getKBtype'](types.SimpleNamespace(device_name='Obscure Board'))
        return scope['KBTYPE']
    assert type_after_a_restart() == 'Chromebook'
    for chosen, used in (('IBM', 'IBM'), ('Apple', 'Apple'), ('Auto-Adapt', 'Chromebook'), ('Windows', 'Windows')):
        cnfg = Settings(str(tmp_path))
        cnfg.override_kbtype = chosen
        cnfg.save_settings()
        assert [type_after_a_restart() for _start in range(3)] == [used] * 3


def test_debug_output_names_everything(tmp_path):
    cnfg = Settings(str(tmp_path))
    cnfg.optspec_layout, cnfg.multi_lang, cnfg.overlay_mask = 'ABC', True, OverlayFlag.TERMINAL_ERGO
    cnfg.set_tray_icon_set('kde', 'symbolic')
    shown = dict(line.strip().split('=', 1) for line in str(cnfg).splitlines() if '=' in line)
    shown = {name.strip(): value.strip() for name, value in shown.items()}
    texts = {**DEFAULT_ROWS, 'optspec_layout': 'ABC', 'multi_lang': 'True'}
    for name, text in texts.items():
        if name != 'overlay_mask':
            assert shown[name] == (f"'{text}'" if name in FIXED_LISTS else text), name
    assert 'overlay_mask' in shown and shown['active_overlays'] == 'TERMINAL_ERGO'
    assert shown['tray_icon_sets'] == "{'kde': 'symbolic'}" and shown['mru_layout'] == "('us', 'default')"


# End of file #
