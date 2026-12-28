"""
The default config's remaps for VSCode's built-in terminal: they apply only when the window title
says that the terminal has the focus, and change nothing for any other title.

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


__version__ = '20261227'

CONFIG_PATH = os.path.join(SHIPPED_DIR, 'default-toshy-config', 'toshy_config.py')

WANTED_NAMES = {
    'toRgxStr', 'terminals', 'termStr', 'vscodes', 'vscodeStr', 'vscode_terminal_names',
    'vscode_in_terminal_Str', 'hmp_is_terminal', 'hmp_is_vscode', 'hmp_is_vscode_in_terminal',
    '_context_pre_check',
}
WANTED_KEYMAPS = {
    'VSCodes built-in terminal',
    'VSCodes overrides for Chromebook/IBM',
    'VSCodes overrides for not Chromebook/IBM',
    'VSCodes',
    'General Terminals',
    'General Terminals - VSCodes built-in terminal',
    'Cmd+Dot not in terminals',
    'GenGUI overrides: Chromebook/IBM',
    'GenGUI overrides: not Chromebook',
    'General GUI',
}
# Names of the config that these keymaps use for shortcuts not looked at here
UNUSED_NAMES = ('toggle_forced_numpad', 'isNumlockClearKey', 'iEF2NT')

EDITOR = 'alpha.txt - project - Visual Studio Code'
IN_TERMINAL = (
    f'{EDITOR} - [focus:Terminal]',
    f'{EDITOR} - [focus:ターミナル] <2>',
    'x [focus:Folders].txt - VSCodium - [focus:終端機] [Superuser]',
)
NOT_IN_TERMINAL = (
    '',
    EDITOR,
    f'{EDITOR} - [focus:]',
    f'{EDITOR} - [focus:Text Editor]',
    f'{EDITOR} - [focus:Terminal Tabs]',
    'Terminal - project - Visual Studio Code - [focus:Folders]',
    'x [focus:Terminal].txt - project - Visual Studio Code',
    'x [focus:Terminal].txt - project - Visual Studio Code - [focus:]',
    'x [focus:Terminal] [draft].txt - VS - [focus:Text Editor]',
)


def _defined_name(node):
    if isinstance(node, ast.FunctionDef):
        return node.name
    if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and node.value.args:
        if getattr(node.value.func, 'id', None) == 'keymap':
            return node.value.args[0].value
    return None


class Editor:
    """The wanted part of the config, asked what it sends in a window."""

    def __init__(self, desktop=None):
        with open(CONFIG_PATH, encoding='utf-8') as config_file:
            tree = ast.parse(config_file.read())
        wanted = WANTED_NAMES | WANTED_KEYMAPS
        nodes = [node for node in tree.body if _defined_name(node) in wanted]
        assert {_defined_name(node) for node in nodes} == wanted
        if desktop:
            # The keymaps of one desktop stand in an 'if' of their own
            blocks = [node for node in tree.body if isinstance(node, ast.If)
                        and ast.unparse(node.test) == f'DESKTOP_ENV == {desktop!r}']
            assert blocks, desktop
            nodes = [node for node in tree.body if node in nodes or node in blocks]
        self.config = {name: getattr(config_api, name) for name in dir(config_api) if name[0] != '_'}
        self.config.update({name: lambda *args: None for name in UNUSED_NAMES})
        self.config.update(clas='clas', name='name', ignore_combo='ignored', OFlag=OFlag,
                            hmp_is_remote=lambda ctx: False, getKBtype=lambda ctx: None,
                            _update_caps_mode_flags=lambda: None, _get_iEF2_context=lambda ctx: None,
                            KBTYPE='Windows', DESKTOP_ENV=desktop,
                            cnfg=SimpleNamespace(screen_has_focus=True, overlay_mask=~0))
        registered = len(config_api._KEYMAPS)
        try:
            exec(compile(ast.Module(body=nodes, type_ignores=[]), CONFIG_PATH, 'exec'), self.config)
            self.keymaps = config_api._KEYMAPS[registered:]
        finally:
            del config_api._KEYMAPS[registered:]
        self.shortcuts = {combo for keymap in self.keymaps for combo in keymap.mappings}

    def sent(self, shortcut, title, wm_class='code', kbtype='Windows', overlays=~0):
        """What the first keymap that applies and has the shortcut sends, or None."""
        window = SimpleNamespace(wm_class=wm_class, wm_name=title, device_name='Some keyboard',
                                    capslock_on=False, numlock_on=True)
        self.config['KBTYPE'] = kbtype
        self.config['cnfg'].overlay_mask = overlays
        self.config['_context_pre_check'](window)
        for keymap in self.keymaps:
            if keymap.matches(window) and shortcut in keymap:
                return keymap[shortcut]
        return None

    def sent_for_all(self, title, **how):
        return {str(shortcut): str(self.sent(shortcut, title, **how)) for shortcut in self.shortcuts}


@pytest.fixture(scope='module')
def editor():
    return Editor()


def test_the_title_gives_the_terminal_its_modmaps_and_shortcuts(editor):
    expected = {
        # Ctrl+Insert and Ctrl+Backspace also work in the terminal's find box, which has the same title.
        # There Shift+Ctrl+C opens another terminal app and Ctrl+W closes a file.
        'RC-c': 'C-Insert', 'LAlt-Backspace': 'C-Backspace',
        'RC-v': 'C-Shift-v', 'RC-Dot': 'C-c', 'RC-Backspace': 'C-u',
        'LC-e': 'End', 'LC-f': 'Right', 'LC-p': 'Up',
    }
    for title in IN_TERMINAL:
        for shortcut, target in expected.items():
            assert editor.sent(C(shortcut), title) == C(target), (title, shortcut)
        assert editor.config['ctx_app_is_terminal'], title
        # The editor's "Close Window" is Shift+Ctrl+W, which "General Terminals" sends for Cmd+W
        for shortcut in ('RC-w', 'RC-n', 'RC-d', 'LC-c', 'LC-r', 'LC-w'):
            assert editor.sent(C(shortcut), title) is None, (title, shortcut)


def test_option_c_does_not_interrupt_on_an_ibm_keyboard(editor):
    # In the text the Alt key code is the physical Ctrl key, in the terminal it is Option
    assert editor.sent(C('LAlt-c'), EDITOR, kbtype='IBM') == C('C-c')
    assert editor.sent(C('LAlt-c'), IN_TERMINAL[0], kbtype='IBM') is None


def test_the_terminal_keeps_maximize_and_the_virtual_consoles(editor):
    expected = {'LC-RC-f': 'Alt-F10'}
    expected.update({f'LC-RC-F{number}': f'C-Alt-F{number}' for number in range(1, 8)})
    for shortcut, target in expected.items():
        # The same as in a terminal app, and nothing for the text, where Ctrl is Super
        assert editor.sent(C(shortcut), IN_TERMINAL[0]) == C(target), shortcut
        assert editor.sent(C(shortcut), '', wm_class='org.kde.konsole') == C(target), shortcut
        assert editor.sent(C(shortcut), EDITOR) is None, shortcut


def test_quit_on_sway_is_the_editors_own():
    # Terminal apps on sway quit with Shift+Ctrl+Q, all others and VSCode with Ctrl+Q
    sway = Editor(desktop='sway')
    for title in IN_TERMINAL + NOT_IN_TERMINAL:
        assert sway.sent(C('RC-Q'), title) == C('C-Q'), title
    assert sway.sent(C('RC-Q'), '', wm_class='org.kde.konsole') == C('Shift-C-Q')
    assert sway.sent(C('RC-Q'), IN_TERMINAL[0], wm_class='gedit') == C('C-Q')


@pytest.mark.parametrize('kbtype', ['Windows', 'Apple', 'IBM', 'Chromebook'])
def test_any_other_title_changes_nothing(editor, kbtype):
    # A window without a title can't carry the marker
    without = editor.sent_for_all('', kbtype=kbtype)
    assert len(without) > 100
    for title in NOT_IN_TERMINAL:
        assert editor.sent_for_all(title, kbtype=kbtype) == without, title
        assert not editor.config['ctx_app_is_terminal'], title


def test_the_marker_counts_only_in_vscode_with_its_shortcuts_enabled(editor):
    marked = IN_TERMINAL[0]
    for wm_class, is_terminal in (('gedit', False), ('org.kde.konsole', True)):
        assert (editor.sent_for_all(marked, wm_class=wm_class)
                == editor.sent_for_all('', wm_class=wm_class)), wm_class
        assert editor.config['ctx_app_is_terminal'] is is_terminal, wm_class
    disabled = ~0 & ~OFlag.VSCODE_SHORTCUTS.value
    assert editor.sent_for_all(marked, overlays=disabled) == editor.sent_for_all('', overlays=disabled)
    assert not editor.config['ctx_app_is_terminal']


# End of file #
