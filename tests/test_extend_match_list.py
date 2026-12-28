"""
extendRgxStr() of the default config: it adds entries to an app list and gives the pattern string
for matchProps(), and a list left empty matches no window instead of every window.

The lines are taken from the config by name and run with the keymapper's real matchProps(),
because loading the whole config needs a running Toshy environment.
"""

import ast
import os
import re
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

from xwaykeyz.config_api import matchProps      # noqa: E402


__version__ = '20261228'

CONFIG_PATH = os.path.join(SHIPPED_DIR, 'default-toshy-config', 'toshy_config.py')

# Each shipped app list that a user can extend, and its pattern string
LIST_STRINGS = {
    'terminals':                    'termStr',
    'term_sigint_preventer_lst':    'term_sigint_preventer_Str',
    'vscodes':                      'vscodeStr',
    'sublimes':                     'sublimeStr',
    'transmissions':                'transmissionStr',
    'remotes':                      'remoteStr',
    'browsers_brave':               'browsers_braveStr',
    'browsers_chrome':              'browsers_chromeStr',
    'browsers_firefox':             'browsers_firefoxStr',
    'browsers_all':                 'browsers_allStr',
    'thunderbirds':                 'thunderbirdStr',
    'filemanagers':                 'filemanagerStr',
}
MATCHERS = {'hmp_is_remote', 'hmp_is_browser', 'hmp_is_firefox_browser', 'hmp_is_chrome_browser'}
WANTED_NAMES = {'toRgxStr', 'extendRgxStr', *LIST_STRINGS, *LIST_STRINGS.values(), *MATCHERS}

WINDOW_CLASSES = ('', 'firefox', 'org.kde.konsole', 'Some-Game-Launcher', 'org.remmina.Remmina')

with open(CONFIG_PATH, encoding='utf-8') as config_file:
    CONFIG_SOURCE = config_file.read()


def _defined_name(node):
    if isinstance(node, ast.FunctionDef):
        return node.name
    if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id
    return None


def _load_config(slice_text=''):
    """The wanted lines of the config, with the text in the 'user_custom_lists' slice."""
    tree = ast.parse(CONFIG_SOURCE)
    slice_line = CONFIG_SOURCE[:CONFIG_SOURCE.index('SLICE_MARK_START: user_custom_lists')].count('\n') + 1
    nodes = [node for node in tree.body if _defined_name(node) in WANTED_NAMES]
    assert {_defined_name(node) for node in nodes} == WANTED_NAMES
    before = [node for node in nodes if node.lineno < slice_line]
    after = [node for node in nodes if node.lineno > slice_line]
    # Neither the function nor a string may come too late, nor a matcher too early, for the slice
    assert {_defined_name(node) for node in after} == MATCHERS
    messages = []
    config = {'matchProps': matchProps, 'sys': sys, 'messages': messages,
                'error': lambda message, ctx=None: messages.append(message)}
    exec(compile(ast.Module(body=before, type_ignores=[]), CONFIG_PATH, 'exec'), config)
    exec(compile(slice_text, 'user slice', 'exec'), config)
    exec(compile(ast.Module(body=after, type_ignores=[]), CONFIG_PATH, 'exec'), config)
    return config


def _window(wm_class):
    return SimpleNamespace(wm_class=wm_class, wm_name='Some title', device_name='Some keyboard',
                            capslock_on=False, numlock_on=True)


def _matched(matcher):
    return [wm_class for wm_class in WINDOW_CLASSES if matcher(_window(wm_class))]


def test_an_empty_list_matches_no_window_and_is_logged():
    config = _load_config('my_games = [\n    # "Some-Game.*",\n]\n\nmy_games_Str = extendRgxStr(my_games)\n')
    pattern = config['my_games_Str']
    assert _matched(matchProps(clas=pattern)) == []
    assert _matched(matchProps(name=pattern)) == []
    assert _matched(matchProps(devn=pattern)) == []
    assert _matched(matchProps(not_clas=pattern)) == list(WINDOW_CLASSES)
    assert len(config['messages']) == 1
    assert 'line 5 ' in config['messages'][0] and 'empty' in config['messages'][0]


def test_the_plain_string_of_an_empty_list_still_matches_every_window():
    # The reason for the function. toRgxStr() itself stays as it is.
    config = _load_config()
    assert _matched(matchProps(clas=config['toRgxStr']([]))) == list(WINDOW_CLASSES)


def test_a_shipped_list_extended_in_the_slice_reaches_its_matcher():
    assert _matched(_load_config()['hmp_is_remote']) == ['org.remmina.Remmina']
    config = _load_config('remoteStr = extendRgxStr(remotes, "Some-Game.*")\n')
    assert _matched(config['hmp_is_remote']) == ['Some-Game-Launcher', 'org.remmina.Remmina']
    assert config['messages'] == []


def test_a_browser_added_as_the_comment_says_is_a_browser_of_its_kind():
    config = _load_config('browsers_firefoxStr = extendRgxStr(browsers_firefox, "some-browser")\n'
                            'browsers_allStr = extendRgxStr(browsers_all, "some-browser")\n')
    window = _window('Some-Browser')
    assert config['hmp_is_firefox_browser'](window)
    assert config['hmp_is_browser'](window)
    assert not config['hmp_is_chrome_browser'](window)


def test_the_examples_in_the_config_comment_run():
    comment = CONFIG_SOURCE[CONFIG_SOURCE.index('# Suggested location for customizing lists'):]
    comment = comment[:comment.index('\n####')]
    example = '\n'.join(line[6:] for line in comment.splitlines() if line.startswith('#     '))
    config = _load_config(example)
    assert _matched(matchProps(clas=config['my_games_Str'])) == ['Some-Game-Launcher']
    assert 'Some-Game-Launcher' in _matched(config['hmp_is_remote'])
    assert config['hmp_is_browser'](_window('some-browser'))
    assert config['messages'] == []


@pytest.mark.parametrize('list_name', sorted(LIST_STRINGS))
def test_without_new_entries_a_shipped_list_gives_its_shipped_string(list_name):
    config = _load_config()
    assert config['extendRgxStr'](config[list_name]) == config[LIST_STRINGS[list_name]]


def test_entries_come_as_strings_or_lists_and_add_up_without_repeats():
    config = _load_config()
    extend, games = config['extendRgxStr'], ['Alpha-Game']
    extend(games, 'Beta-Game', ['Gamma.*', 'Alpha-Game'], 'Beta-Game')
    pattern = extend(games, 'delta')
    assert games == ['Alpha-Game', 'Beta-Game', 'Gamma.*', 'delta']
    assert extend(games, 'delta') == pattern
    for wm_class in ('alpha-game', 'Beta-Game', 'GammaRay', 'Delta'):
        assert re.search(pattern, wm_class, re.I), wm_class
    assert not re.search(pattern, 'Beta-Game-Two', re.I)


@pytest.mark.parametrize('wrong_entries', [(7,), ('fine', None), (['fine', 7, 'also fine'],)])
def test_a_wrong_type_is_refused_and_leaves_the_list_alone(wrong_entries):
    config = _load_config()
    games = ['Alpha-Game']
    with pytest.raises(TypeError):
        config['extendRgxStr'](games, *wrong_entries)
    assert games == ['Alpha-Game']


def test_a_string_in_place_of_the_list_is_refused():
    config = _load_config()
    with pytest.raises(TypeError):
        config['extendRgxStr'](config['remoteStr'], 'Some-Game.*')


# End of file #
