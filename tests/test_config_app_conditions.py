"""
Which windows some app-specific conditions of the default config apply to, and what some of its
keymaps send there.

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

from xwaykeyz import config_api                 # noqa: E402
from xwaykeyz.config_api import C, matchProps   # noqa: E402


__version__ = '20261226'

CONFIG_PATH = os.path.join(SHIPPED_DIR, 'default-toshy-config', 'toshy_config.py')

# The names to take from the config, in the order the config defines them.
WANTED_NAMES = (
    'toRgxStr',
    'vscodes',
    'vscodes',      # defined, then casefolded
    'vscodeStr',
    'dialogs_CloseWin_lod',
    'hmp_is_vscode',
    'hmp_is_libreoffice_any_part',
    'hmp_is_libreoffice_calc',
    'file_open_save_dialogs',
    'hmp_is_zed',
    'hmp_is_kate',
    'hmp_is_kwrite',
    'hmp_is_okular',
    'tab_UI_fix_CtrlAltPgUp_lst',
    'tab_UI_fix_CtrlAltPgUp_Str',
    'hmp_is_tab_UI_fix_CtrlAltPgUp',
)

# The keymaps to take from the config, which may be in any order there.
WANTED_KEYMAPS = {
    'LibreOffice Calc',
    'LibreOffice',
    'Zed code editor',
    'VSCodes',
    'Kate Advanced Text Editor',
    'KWrite text editor',
    'Okular document viewer',
    'General GUI',
}
# Names of the config that these keymaps use for shortcuts not looked at here.
UNUSED_NAMES = ('toggle_forced_numpad', 'isNumlockClearKey', 'iEF2NT', 'ignore_combo')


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


@pytest.fixture(scope='module')
def config_keymaps(config_names):
    """The wanted keymaps, registered by the keymapper's own keymap() in the config's order."""
    with open(CONFIG_PATH, encoding='utf-8') as config_file:
        tree = ast.parse(config_file.read())
    nodes = [node for node in tree.body
                if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                and getattr(node.value.func, 'id', None) == 'keymap'
                and node.value.args[0].value in WANTED_KEYMAPS]
    assert sorted(node.value.args[0].value for node in nodes) == sorted(WANTED_KEYMAPS)
    namespace = {name: getattr(config_api, name) for name in dir(config_api) if name[0] != '_'}
    namespace.update({name: lambda *args: None for name in UNUSED_NAMES})
    namespace.update(config_names, cnfg=SimpleNamespace(screen_has_focus=True),
                        ctx_ovl_macos_globals=True, ctx_ovl_vscode_shortcuts=True,
                        ctx_app_is_remote=False)
    registered = len(config_api._KEYMAPS)
    try:
        exec(compile(ast.Module(body=nodes, type_ignores=[]), CONFIG_PATH, 'exec'), namespace)
        return config_api._KEYMAPS[registered:]
    finally:
        del config_api._KEYMAPS[registered:]


def _sent(keymaps, wm_class, shortcut):
    """What the first keymap that applies and has the shortcut sends, as the keymapper picks it.
    None when no keymap has it and the app gets the keys as they are."""
    # A pressed modifier is the left or the right one; keymap() files 'Shift', 'Super' and
    # 'Alt' under both
    pressed = C(shortcut.replace('Shift-', 'LShift-').replace('Super-', 'LSuper-')
                        .replace('Alt-', 'LAlt-'))
    for keymap in keymaps:
        if keymap.matches(_window(wm_class)) and pressed in keymap:
            return keymap[pressed]
    return None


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


def test_calc_moves_to_the_edge_of_the_data(config_keymaps):
    for arrow in ('Left', 'Right', 'Up', 'Down'):
        assert _sent(config_keymaps, 'libreoffice-calc', f'RC-{arrow}') == C(f'C-{arrow}')
        assert _sent(config_keymaps, 'libreoffice-calc', f'Shift-RC-{arrow}') == C(f'Shift-C-{arrow}')
    assert _sent(config_keymaps, 'libreoffice-calc', 'RC-comma') == C('Alt-F12')


def test_the_other_libreoffice_parts_keep_the_general_arrow_shortcuts(config_keymaps):
    general = {'Left': 'Home', 'Right': 'End', 'Up': 'C-Home', 'Down': 'C-End'}
    for part in ('writer', 'impress', 'draw'):
        for arrow, target in general.items():
            assert _sent(config_keymaps, f'libreoffice-{part}', f'RC-{arrow}') == C(target)
            assert _sent(config_keymaps, f'libreoffice-{part}', f'Shift-RC-{arrow}') == C(f'Shift-{target}')


def test_zed_gets_its_own_shortcuts(config_keymaps):
    expected = {
        'RC-g': 'F3', 'Shift-RC-g': 'Shift-F3', 'Super-g': 'C-g', 'RC-Dot': 'C-Dot',
        'RC-Alt-Left': 'C-Page_Up', 'RC-Alt-Right': 'C-Page_Down',
        'RC-Alt-Up': 'Shift-Alt-Up', 'RC-Alt-Down': 'Shift-Alt-Down',
        'Super-RC-Right': 'Shift-Alt-Right', 'Super-RC-Left': 'Shift-Alt-Left',
        'RC-Left': 'Home',      # from the general keymap, which goes on applying
    }
    for wm_class in ('dev.zed.Zed', 'dev.zed.Zed-Preview', 'dev.zed.Zed-Nightly'):
        for shortcut, target in expected.items():
            assert _sent(config_keymaps, wm_class, shortcut) == C(target), (wm_class, shortcut)
        # Delete to the start of the line
        assert _sent(config_keymaps, wm_class, 'RC-Backspace') == [C('Shift-Home'), C('Backspace')], wm_class
    assert _sent(config_keymaps, 'org.gnome.Zedit', 'RC-g') is None


def test_vscode_deletes_left_of_the_cursor_with_backspace(config_keymaps):
    """Delete would take the character to the right when nothing is left of the cursor."""
    for wm_class in ('code', 'codium', 'com.visualstudio.CodeOSS', 'cursor'):
        sent = _sent(config_keymaps, wm_class, 'RC-Backspace')
        assert sent == [C('Shift-Home'), C('Backspace')], wm_class
    assert _sent(config_keymaps, 'gedit', 'RC-Backspace') == C('C-Shift-Backspace')


def test_find_and_go_to_shortcuts_of_kde_apps(config_keymaps):
    for app_class in ('okular', 'org.kde.okular', 'kwrite', 'org.kde.kwrite'):
        assert _sent(config_keymaps, app_class, 'RC-g') == C('F3'), app_class
        assert _sent(config_keymaps, app_class, 'Shift-RC-g') == C('Shift-F3'), app_class
        assert _sent(config_keymaps, app_class, 'Super-g') == C('C-g'), app_class
    for app_class in ('kate', 'org.kde.kate'):
        assert _sent(config_keymaps, app_class, 'RC-g') == C('F3'), app_class
        assert _sent(config_keymaps, app_class, 'Shift-RC-g') is None, app_class
        assert _sent(config_keymaps, app_class, 'Super-g') == C('C-g'), app_class
    # Only the find shortcuts: Okular's settings are in the docs' KDE block
    assert _sent(config_keymaps, 'org.kde.okular', 'RC-comma') is None
    assert _sent(config_keymaps, 'org.kde.gwenview', 'RC-g') is None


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
