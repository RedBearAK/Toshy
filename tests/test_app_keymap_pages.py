"""
The keymap blocks in 'docs/app-keymaps/', loaded the way a user's config loads them.

Each page has one Python block to paste into the 'user_apps' slice. The blocks run here with the
keymapper's real API. The class lists and names they must not collide with are read from the
default config, which cannot be loaded as a whole without a running Toshy environment.
"""

import ast
import os
import re
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR     # noqa: E402

from xwaykeyz import config_api                 # noqa: E402
from xwaykeyz.models.combo import Combo         # noqa: E402


__version__ = '20261226'

PAGES_DIR   = os.path.join(REPO_DIR, 'docs', 'app-keymaps')
CONFIG_PATH = os.path.join(SHIPPED_DIR, 'default-toshy-config', 'toshy_config.py')

# Classes each page's keymaps apply to, by keymap name, and near misses they leave alone.
WINDOWS = {
    'User app: Evince':             (['org.gnome.Evince', 'evince'], ['org.gnome.Papers']),
    'User app: Geany':              (['Geany', 'geany'], ['geany-helper']),
    'User app: KDE preferences':    (['okular', 'org.kde.okular', 'org.kde.gwenview', 'digikam',
                                        'org.kde.digikam', 'org.kde.kdevelop', 'org.kde.elisa'],
                                        ['kate', 'org.kde.dolphin', 'okularpart']),
    'User app: KDE find':           (['okular', 'org.kde.okular', 'org.kde.kdevelop'],
                                        ['org.kde.gwenview', 'org.kde.elisa', 'kate']),
    'User app: LibreOffice find and replace':
                                    (['libreoffice-writer', 'libreoffice-calc',
                                        'libreoffice-impress', 'libreoffice-draw'],
                                        ['libreoffice-math', 'soffice']),
    'User app: LibreOffice Calc':   (['libreoffice-calc'],
                                        ['libreoffice-writer', 'libreoffice-calculator']),
    'User app: Mousepad':           (['Mousepad', 'org.xfce.mousepad'], ['mousepad-settings']),
    'User app: Pluma':              (['Pluma', 'pluma'], ['xed', 'pluma-plugins']),
    'User app: qBittorrent':        (['qbittorrent', 'org.qbittorrent.qBittorrent'],
                                        ['transmission-qt']),
    'User app: Slack':              (['Slack', 'com.slack.Slack'], ['slackware']),
    'User app: VLC':                (['vlc', 'org.videolan.VLC'], ['vlc-remote']),
    'User app: Zed':                (['dev.zed.Zed', 'dev.zed.Zed-Preview'], ['zed', 'zeditor']),
}

# Shortcuts that mean the same in every app, as the index page tells writers of new blocks.
KEPT_SHORTCUTS = [f'RC-{key}' for key in ('z', 'x', 'c', 'v', 'a', 's', 'w', 'q', 'Tab')]

block_rgx       = re.compile(r'^```python\n(.*?)^```$', re.M | re.S)
index_link_rgx  = re.compile(r'^\| \[[^\]]+\]\(([\w-]+\.md)\).*\| ([^|]+) \|$', re.M)
tried_rgx       = re.compile(r'^Tried in the app: (yes|no|partly)\b', re.M)


def _read(path):
    with open(path, encoding='utf-8') as text_file:
        return text_file.read()


PAGES = sorted(name for name in os.listdir(PAGES_DIR)
                if name.endswith('.md') and name != 'README.md')


def _block(page):
    blocks = block_rgx.findall(_read(os.path.join(PAGES_DIR, page)))
    assert len(blocks) == 1, f"'{page}' needs exactly one Python block"
    return blocks[0]


def _assigned_names(tree):
    return [target.id for node in ast.walk(tree) if isinstance(node, ast.Assign)
            for target in node.targets if isinstance(target, ast.Name)]


def _keymap_names(tree):
    return [node.args[0].value for node in ast.walk(tree)
            if isinstance(node, ast.Call) and getattr(node.func, 'id', None) == 'keymap'
            and isinstance(node.args[0], ast.Constant)]


@pytest.fixture(scope='module')
def config_tree():
    return ast.parse(_read(CONFIG_PATH))


@pytest.fixture(scope='module')
def loaded():
    """All blocks run one below the other, as in a config that has every one of them.
    Gives the namespace and the keymaps by name."""
    state = SimpleNamespace(screen_has_focus=True)
    namespace = {name: getattr(config_api, name) for name in dir(config_api) if name[0] != '_'}
    namespace.update(cnfg=state, ctx_ovl_macos_globals=True)
    registered = len(config_api._KEYMAPS)
    try:
        for page in PAGES:
            exec(compile(_block(page), page, 'exec'), namespace)
        keymaps = config_api._KEYMAPS[registered:]
    finally:
        del config_api._KEYMAPS[registered:]
    return namespace, {keymap.name: keymap for keymap in keymaps}


def _window(wm_class):
    return SimpleNamespace(wm_class=wm_class, wm_name='Some title', device_name='Some keyboard',
                            capslock_on=False, numlock_on=True)


def test_the_index_and_the_pages_agree():
    index = dict(index_link_rgx.findall(_read(os.path.join(PAGES_DIR, 'README.md'))))
    assert sorted(index) == PAGES
    for page, tried in index.items():
        on_page = tried_rgx.search(_read(os.path.join(PAGES_DIR, page)))
        assert on_page, f"'{page}' does not say whether it was tried"
        assert on_page[1] == tried, page


def test_names_are_used_once_and_not_by_the_config(config_tree):
    trees = [ast.parse(_block(page)) for page in PAGES]
    for collect in (_assigned_names, _keymap_names):
        names = [name for tree in trees for name in collect(tree)]
        assert names and len(names) == len(set(names))
        assert not set(names) & set(collect(config_tree))


def test_the_names_the_blocks_use_exist_before_the_slice(config_tree):
    """A block may use what the config defines above the 'user_apps' slice, and nothing below."""
    slice_line = _read(CONFIG_PATH).split('SLICE_MARK_START: user_apps')[0].count('\n') + 1
    above = [node for node in config_tree.body if node.lineno < slice_line]
    defined = set(dir(config_api))
    for node in above:
        defined.update(_assigned_names(node))
        defined.update(name for part in ast.walk(node) if isinstance(part, ast.Global)
                        for name in part.names)
    for page in PAGES:
        tree = ast.parse(_block(page))
        used = {node.id for node in ast.walk(tree)
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
        assert used - set(_assigned_names(tree)) - {'ctx'} <= defined, page


def test_every_keymap_applies_to_its_app_only(loaded):
    _, keymaps = loaded
    assert sorted(keymaps) == sorted(WINDOWS)
    for name, (own, others) in WINDOWS.items():
        applies = keymaps[name].conditional
        for wm_class in own:
            assert applies(_window(wm_class)), (name, wm_class)
        for wm_class in others:
            assert not applies(_window(wm_class)), (name, wm_class)


def test_keymaps_are_off_without_focus_and_when_toshy_turns_its_shortcuts_off(loaded):
    namespace, keymaps = loaded
    for name, (own, _) in WINDOWS.items():
        window = _window(own[0])
        namespace['cnfg'].screen_has_focus = False
        try:
            assert not keymaps[name].conditional(window), name
        finally:
            namespace['cnfg'].screen_has_focus = True
        namespace['ctx_ovl_macos_globals'] = False
        try:
            assert not keymaps[name].conditional(window), name
        finally:
            namespace['ctx_ovl_macos_globals'] = True


def test_no_app_of_the_config_lists_is_matched(loaded, config_tree):
    """Terminals, remote clients, browsers, file managers and editors have their own shortcuts."""
    _, keymaps = loaded
    wanted = ('terminals', 'vscodes', 'sublimes', 'remotes', 'browsers_brave', 'browsers_chrome',
                'browsers_firefox', 'filemanagers')
    listed = {}
    for node in config_tree.body:
        if (isinstance(node, ast.Assign) and isinstance(node.value, ast.List)
                and getattr(node.targets[0], 'id', None) in wanted):
            listed[node.targets[0].id] = [item.value for item in node.value.elts
                                            if isinstance(item, ast.Constant)]
    assert sorted(listed) == sorted(wanted) and all(listed.values())
    for name, keymap in keymaps.items():
        for list_name, classes in listed.items():
            for wm_class in classes:
                assert not keymap.conditional(_window(wm_class)), (name, list_name, wm_class)


def test_blocks_leave_the_common_shortcuts_alone(loaded):
    namespace, keymaps = loaded
    for name, keymap in keymaps.items():
        assert keymap.mappings, name
        assert all(isinstance(combo, Combo) for combo in keymap.mappings), name
        for shortcut in KEPT_SHORTCUTS:
            assert namespace['C'](shortcut) not in keymap.mappings, (name, shortcut)


# End of file #
