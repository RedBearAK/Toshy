"""
Which windows some app-specific conditions of the default config apply to.

The lines are taken from the config by name and run with the keymapper's real matchProps(),
because loading the whole config needs a running Toshy environment.
"""

import ast
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

from xwaykeyz.config_api import matchProps      # noqa: E402


__version__ = '20261226'

CONFIG_PATH = os.path.join(SHIPPED_DIR, 'default-toshy-config', 'toshy_config.py')

# The names to take from the config, in the order the config defines them.
WANTED_NAMES = (
    'toRgxStr',
    'dialogs_CloseWin_lod',
    'hmp_is_libreoffice_any_part',
    'file_open_save_dialogs',
    'tab_UI_fix_CtrlAltPgUp_lst',
    'tab_UI_fix_CtrlAltPgUp_Str',
    'hmp_is_tab_UI_fix_CtrlAltPgUp',
)


def _defined_name(node):
    if isinstance(node, ast.FunctionDef):
        return node.name
    if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id
    return None


@pytest.fixture(scope='module')
def config_names():
    with open(CONFIG_PATH, encoding='utf-8') as config_file:
        tree = ast.parse(config_file.read())
    nodes = [node for node in tree.body if _defined_name(node) in WANTED_NAMES]
    assert [_defined_name(node) for node in nodes] == list(WANTED_NAMES)
    namespace = {'matchProps': matchProps, 'clas': 'clas', 'name': 'name', 'not_name': 'not_name'}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), CONFIG_PATH, 'exec'), namespace)
    return namespace


def _window(wm_class, wm_name='Some title'):
    return SimpleNamespace(wm_class=wm_class, wm_name=wm_name, device_name='Some keyboard',
                            capslock_on=False, numlock_on=True)


def _any_matches(list_of_dicts, window):
    return any(matchProps(**dct)(window) for dct in list_of_dicts)


def test_libreoffice_preferences_cover_every_part(config_names):
    applies = config_names['hmp_is_libreoffice_any_part']
    for part in ('writer', 'calc', 'impress', 'draw', 'math', 'base', 'startcenter'):
        assert applies(_window(f'libreoffice-{part}')), part
    for other in ('libreoffice-calculator', 'soffice', 'org.kde.calligra'):
        assert not applies(_window(other)), other


def test_pluma_is_among_the_apps_with_ctrl_alt_page_tab_switching(config_names):
    applies = config_names['hmp_is_tab_UI_fix_CtrlAltPgUp']
    for app_class in ('Pluma', 'pluma', 'gedit', 'xed'):
        assert applies(_window(app_class)), app_class
    assert not applies(_window('mousepad'))


def test_totem_dialogs_close_under_both_class_names(config_names):
    dialogs = config_names['dialogs_CloseWin_lod']
    for app_class in ('Totem', 'org.gnome.Totem'):
        assert _any_matches(dialogs, _window(app_class, 'Preferences')), app_class
        assert not _any_matches(dialogs, _window(app_class, 'Videos')), app_class
    # The main window in French, in Polish and in newer versions
    for title in ('Vidéos', 'Filmy', 'Totem'):
        assert not _any_matches(dialogs, _window('org.gnome.Totem', title)), title


def test_file_dialogs_of_the_firefox_family(config_names):
    dialogs = config_names['file_open_save_dialogs']
    for app_class in ('firefox', 'LibreWolf', 'zen', 'floorp', 'firedragon', 'Tor Browser'):
        assert _any_matches(dialogs, _window(app_class, 'Open File')), app_class
        assert _any_matches(dialogs, _window(app_class, 'Save As')), app_class
        assert not _any_matches(dialogs, _window(app_class, 'Open File - Browser')), app_class
    assert not _any_matches(dialogs, _window('gedit', 'Open File'))


# End of file #
