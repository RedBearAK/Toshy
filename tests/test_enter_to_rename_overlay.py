"""
The "Enter to Rename" overlay in the default config: Enter becomes F2 in file managers only while
the overlay is on, and Cmd+Left/Right keep telling a text field from the file list either way.

The lines are taken from the config by name and run with the keymapper's real matchProps() and
keymap(), because loading the whole config needs a running Toshy environment.
"""

import ast
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

from xwaykeyz import config_api                 # noqa: E402
from xwaykeyz.config_api import C               # noqa: E402

from toshy_common.overlay_context import OverlayFlag as OFlag    # noqa: E402
from toshy_common.overlay_context import DEFAULT_OVERLAY_MASK    # noqa: E402


__version__ = '20261228'

CONFIG_PATH = os.path.join(SHIPPED_DIR, 'default-toshy-config', 'toshy_config.py')

WANTED_NAMES = {
    'toRgxStr', 'filemanagers', 'filemanagerStr', 'hmp_is_filemanager', 'hmp_is_findolph',
    '_enter_is_F2', '_enter_F2_last_app_class', 'iEF2', '_get_iEF2_context', '_context_pre_check',
}
WANTED_KEYMAPS = {
    'Overrides for Findolph - Finder Mods',
    'General File Managers - Enter to Rename off',
    'General File Managers - Finder Mods',
}

RENAME_ON = DEFAULT_OVERLAY_MASK
RENAME_OFF = DEFAULT_OVERLAY_MASK & ~OFlag.ENTER_TO_RENAME
FINDER_OFF = RENAME_OFF & ~OFlag.FINDER_MODS
FINDOLPH = 'io.github.redbearak.Findolph'
MANAGERS = ('org.kde.dolphin', 'org.gnome.Nautilus', 'thunar')


def _defined_name(node):
    if isinstance(node, ast.FunctionDef):
        return node.name
    if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and node.value.args:
        if getattr(node.value.func, 'id', None) == 'keymap':
            return node.value.args[0].value
    return None


class FileManager:
    """The wanted part of the config, asked what it sends key after key."""

    def __init__(self):
        with open(CONFIG_PATH, encoding='utf-8') as config_file:
            tree = ast.parse(config_file.read())
        wanted = WANTED_NAMES | WANTED_KEYMAPS
        nodes = [node for node in tree.body if _defined_name(node) in wanted]
        assert {_defined_name(node) for node in nodes} == wanted
        self.config = {name: getattr(config_api, name) for name in dir(config_api) if name[0] != '_'}
        self.config.update(clas='clas', name='name', OFlag=OFlag, KBTYPE='Windows',
                            KeyContext=object, debug=lambda *args, **kwargs: None,
                            hmp_is_remote=lambda ctx: False, hmp_is_terminal=lambda ctx: False,
                            hmp_is_vscode_in_terminal=lambda ctx: False,
                            getKBtype=lambda ctx: None, _update_caps_mode_flags=lambda: None,
                            cnfg=SimpleNamespace(screen_has_focus=True, overlay_mask=0))
        registered = len(config_api._KEYMAPS)
        try:
            exec(compile(ast.Module(body=nodes, type_ignores=[]), CONFIG_PATH, 'exec'), self.config)
            self.keymaps = config_api._KEYMAPS[registered:]
        finally:
            del config_api._KEYMAPS[registered:]

    def press(self, wm_class, overlays, *shortcuts):
        """What each shortcut sends, pressed one after the other; None when it passes unchanged."""
        window = SimpleNamespace(wm_class=wm_class, wm_name='Some folder', capslock_on=False,
                                    device_name='Some keyboard', numlock_on=True)
        self.config['cnfg'].overlay_mask = overlays
        return [self._sent(window, C(shortcut)) for shortcut in shortcuts]

    def _sent(self, window, pressed):
        self.config['_context_pre_check'](window)
        for keymap in self.keymaps:
            if keymap.matches(window) and pressed in keymap:
                output = keymap[pressed]
                return output(window)[0] if callable(output) else output
        return None


@pytest.fixture
def manager():
    return FileManager()


@pytest.mark.parametrize('wm_class', MANAGERS)
def test_overlay_on_enter_renames(manager, wm_class):
    assert manager.press(wm_class, RENAME_ON, 'Enter', 'RC-Left', 'Enter', 'RC-Left', 'Enter') == [
        C('F2'), C('Home'), C('Enter'), C('Alt-Left'), C('F2')]


@pytest.mark.parametrize('wm_class', MANAGERS)
def test_overlay_off_enter_stays_enter(manager, wm_class):
    # The file list first: Enter opens a folder there, and Cmd+Left must go back from it
    assert manager.press(wm_class, RENAME_OFF, 'Enter', 'RC-Left', 'Enter', 'Enter', 'RC-Right') == [
        C('Enter'), C('Alt-Left'), C('Enter'), C('Enter'), C('Alt-Right')]


@pytest.mark.parametrize('wm_class', MANAGERS)
def test_overlay_off_text_fields_are_still_told_apart(manager, wm_class):
    assert manager.press(wm_class, RENAME_OFF, 'RC-L', 'RC-Left', 'RC-Right', 'Enter', 'RC-Left') == [
        C('C-L'), C('Home'), C('End'), C('Enter'), C('Alt-Left')]


@pytest.mark.parametrize('overlays', [RENAME_ON, RENAME_OFF])
@pytest.mark.parametrize('wm_class', MANAGERS + (FINDOLPH,))
def test_the_rename_key_starts_a_text_field(manager, wm_class, overlays):
    # Enter ends the name and must not be sent as F2, which would start over
    assert manager.press(wm_class, overlays, 'F2', 'RC-Left', 'RC-Right', 'Enter', 'RC-Left') == [
        C('F2'), C('Home'), C('End'), C('Enter'), C('Alt-Left')]
    assert manager.press(wm_class, overlays, 'F2', 'Esc', 'RC-Right') == [
        C('F2'), C('Esc'), C('Alt-Right')]


def test_overlay_changed_while_a_name_is_edited(manager):
    assert manager.press('thunar', RENAME_ON, 'Enter') == [C('F2')]
    assert manager.press('thunar', RENAME_OFF, 'RC-Left', 'Enter', 'RC-Left') == [
        C('Home'), C('Enter'), C('Alt-Left')]
    assert manager.press('thunar', RENAME_ON, 'Enter') == [C('F2')]


def test_findolph_renames_by_itself_with_either_setting(manager):
    keys = ('Enter', 'RC-Left', 'Enter', 'RC-Left')
    expected = [C('Enter'), C('Home'), C('Enter'), C('Alt-Left')]
    assert manager.press(FINDOLPH, RENAME_ON, *keys) == expected
    assert manager.press(FINDOLPH, RENAME_OFF, *keys) == expected


def test_no_remap_without_finder_mods_or_in_other_apps(manager):
    assert manager.press('thunar', FINDER_OFF, 'Enter', 'RC-Left') == [None, None]
    assert manager.press('org.kde.kate', RENAME_OFF, 'Enter', 'RC-Left') == [None, None]
