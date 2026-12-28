#!/usr/bin/env python3
"""
tests/test_barebones_user_file.py

'my_keymaps.py', the nearly empty file for the user's own keymaps beside a "barebones" config, and
the editor settings 'pyrightconfig.json': the installer's own copy step in a scratch home (the
helper of 'tests/test_login_entries_after_copy.py'), and the installed config loaded by the
keymapper's own eval_config() in a child process.

- A first barebones install makes both files, and the config loads the example keymap. The normal
  config gets neither file.
- An update of a barebones config makes them with the example commented out, so that nothing the
  user has in the 'barebones_user_cfg' slice runs twice. The next update leaves both as they are, and
  the backup has them. Files, or links that lead nowhere, that have these names already stay.
- The 'pyrightconfig.json' of an older Toshy's layout is replaced.
- Without 'my_keymaps.py' the config loads and names it in one line. An error in it stops the
  config, with that file's name and line. A module 'my_keymaps' that a slice imports runs once.
- Its first two lines run nothing and are not needed. The names they give to an editor (those at the
  top level of the config, and the keymapper's API) are there when the config has loaded.
"""
__version__ = '20261228'

import os
import re
import ast
import sys
import json
import subprocess

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR                                     # noqa: E402
from tests.test_login_entries_after_copy import SLICE_TEXT, _Update, _write, installer     # noqa: E402

EXAMPLE = 'Currency character overlay'
DIAGNOSTICS = 'Diagnostics (MultiTap)'
OLD_EXAMPLE = (f'keymap("{EXAMPLE}", {{\n    C("RAlt-Key_4"):            UC(0x00A3),\n'
                '}, when = lambda _: True is True)\n')
CHILD_KEYMAPPER = """
import os, sys, json
from xwaykeyz import cli, config_api
status = 0
try:
    cli.eval_config(sys.argv[1])
except BaseException:
    cli.print_config_traceback()
    status = 1
sys.dont_write_bytecode = True
print('\\nFOUND ' + json.dumps({'keymaps': [keymap.name for keymap in config_api._KEYMAPS],
                              'names': sorted(vars(cli)), 'imported': 'toshy_config' in sys.modules}))
sys.stdout.flush()
os._exit(status)
"""


def _read(*parts):
    with open(os.path.join(*parts), encoding='utf-8') as file:
        return file.read()


def _install(update, barebones=None):
    installer.this_file_dir = REPO_DIR
    update.new_run()
    installer.cnfg.barebones_config = barebones
    assert update.run('install') == 'next step', update.output.getvalue()


def _load(update):
    """Status, what the child found, and all it printed"""
    env = {name: value for name, value in os.environ.items() if name != 'PYTHONPATH'}
    env.update(HOME=update.home, XDG_SESSION_TYPE='x11', LANG='C.UTF-8', PYTHONDONTWRITEBYTECODE='1',
                PATH=os.path.join(update.root, 'no programs here'))
    result = subprocess.run([sys.executable, '-c', CHILD_KEYMAPPER, os.path.join(update.toshy_dir, 'toshy_config.py')],
                            cwd='/', env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=60)
    printed = result.stdout.decode('utf-8', 'replace')
    return result.returncode, json.loads(printed.rpartition('FOUND ')[2]), printed


def _old_barebones_config(update, body):
    _write(os.path.join(update.toshy_dir, 'toshy_config.py'),
            '# old\n' + SLICE_TEXT.format(name='barebones_user_cfg', body=body))


@pytest.fixture
def new_barebones():
    with _Update(old_install=False) as update:
        _install(update, barebones=True)
        yield update


def test_first_install_makes_the_files_and_loads_them(new_barebones):
    toshy_dir = new_barebones.toshy_dir
    for name, clean_copy_name in (('my_keymaps.py', 'my_keymaps_barebones.py'),
                                    ('pyrightconfig.json', 'pyrightconfig_barebones.json')):
        assert _read(toshy_dir, name) == _read(SHIPPED_DIR, 'default-toshy-config', clean_copy_name), name
    settings = json.loads(_read(toshy_dir, 'pyrightconfig.json'))
    assert (settings['venvPath'], settings['venv'], settings['extraPaths']) == ('.', '.venv', ['app'])
    before = set(os.listdir(toshy_dir))
    status, found, printed = _load(new_barebones)
    assert (status, found['keymaps']) == (0, [EXAMPLE, DIAGNOSTICS]), printed
    assert set(os.listdir(toshy_dir)) - before <= {'toshy_user_preferences.sqlite'}


def test_normal_config_gets_neither_file():
    with _Update() as update:
        _install(update)
        assert not {'my_keymaps.py', 'pyrightconfig.json'} & set(os.listdir(update.toshy_dir))
        assert 'my_keymaps' not in update.output.getvalue()


@pytest.mark.parametrize('slice_body, keymaps', [
    (OLD_EXAMPLE, [EXAMPLE]),                                           # as an older version made it
    ('# nothing left here\n', []),
    ('for app in ("foot", "kitty", "st"):\n    keymap(app, {C("F9"): C("F2")})\n' + OLD_EXAMPLE,
        ['foot', 'kitty', 'st', EXAMPLE]),
])
def test_updates_keep_what_the_user_has(slice_body, keymaps):
    with _Update() as update:
        _old_barebones_config(update, slice_body)
        _write(os.path.join(update.toshy_dir, 'pyrightconfig.json'), '{"of": "the older layout"}\n')
        _install(update)
        status, found, printed = _load(update)
        assert (status, found['keymaps']) == (0, keymaps + [DIAGNOSTICS]), printed
        assert '"venvPath"' in _read(update.toshy_dir, 'pyrightconfig.json')
        # The example works when the marks are taken away
        shipped = _read(SHIPPED_DIR, 'default-toshy-config', 'my_keymaps_barebones.py')
        made = _read(update.toshy_dir, 'my_keymaps.py')
        assert made != shipped and made.count('\n') == shipped.count('\n')
        intro_text, _, example_text = made.partition('# keymap(')
        assert intro_text + re.sub('^# ', '', '# keymap(' + example_text, flags=re.MULTILINE) == shipped

        own_files = {'my_keymaps.py': 'keymap("My own", {C("F7"): C("F8")})\n', 'pyrightconfig.json': '{}\n'}
        for name, text in own_files.items():
            _write(os.path.join(update.toshy_dir, name), text)
        os.rename(installer.cnfg.config_backup_dir_path, installer.cnfg.config_backup_dir_path + '-first')
        _install(update)
        for name, text in own_files.items():
            assert _read(update.toshy_dir, name) == text, name
            assert _read(installer.cnfg.config_backup_dir_path, name) == text, name
        assert _load(update)[1]['keymaps'] == keymaps + ['My own', DIAGNOSTICS]


def test_links_with_these_names_stay():
    with _Update(old_install=False) as update:
        dotfiles = os.path.join(update.root, 'dotfiles')
        _write(os.path.join(dotfiles, 'keys.py'), 'keymap("From dotfiles", {C("F7"): C("F8")})\n')
        os.makedirs(update.toshy_dir)
        links = {'my_keymaps.py': os.path.join(dotfiles, 'keys.py'), 'pyrightconfig.json': dotfiles + '/gone'}
        for name, target in links.items():
            os.symlink(target, os.path.join(update.toshy_dir, name))
        _install(update, barebones=True)
        # The config as a link, too: 'my_keymaps.py' is the one beside the link
        os.rename(os.path.join(update.toshy_dir, 'toshy_config.py'), os.path.join(dotfiles, 'config.py'))
        os.symlink(os.path.join(dotfiles, 'config.py'), os.path.join(update.toshy_dir, 'toshy_config.py'))
        assert {name: os.readlink(os.path.join(update.toshy_dir, name)) for name in links} == links
        status, found, printed = _load(update)
        assert (status, found['keymaps']) == (0, ['From dotfiles', DIAGNOSTICS]), printed


def test_missing_file_is_named_and_does_not_stop_the_config(new_barebones):
    path = os.path.join(new_barebones.toshy_dir, 'my_keymaps.py')
    os.remove(path)
    status, found, printed = _load(new_barebones)
    assert (status, found['keymaps']) == (0, [DIAGNOSTICS]), printed
    assert len([line for line in printed.splitlines() if f"'{path}'" in line]) == 1, printed


@pytest.mark.parametrize('bad_line, message', [
    ('keymap("x", {C("a") C("b")})', r'SyntaxError: .*\(my_keymaps\.py, line {line}\)'),
    ('undefined_thing("x")', r'my_keymaps\.py", line {line}, in <module>\n(?:.*\n)*NameError: '),
])
def test_error_in_it_names_the_file_and_line(new_barebones, bad_line, message):
    path = os.path.join(new_barebones.toshy_dir, 'my_keymaps.py')
    text = _read(path)
    _write(path, text + bad_line + '\n')
    status, _, printed = _load(new_barebones)
    assert status == 1 and re.search(message.format(line=text.count('\n') + 1), printed), printed


def test_module_that_a_slice_imports_runs_once():
    with _Update() as update:
        _old_barebones_config(update, 'import my_keymaps\n')
        _write(os.path.join(update.toshy_dir, 'my_keymaps.py'),
                'from xwaykeyz.config_api import *\nkeymap("Imported", {C("F7"): C("F8")})\n')
        _install(update)
        status, found, printed = _load(update)
        assert (status, found['keymaps']) == (0, ['Imported', DIAGNOSTICS]), printed


def test_first_two_lines_are_for_the_editor_only(new_barebones):
    path = os.path.join(new_barebones.toshy_dir, 'my_keymaps.py')
    lines = _read(path).splitlines(keepends=True)
    assert lines[0] == 'from typing import TYPE_CHECKING\n'
    assert lines[1].startswith('if TYPE_CHECKING: from toshy_config import *')
    _, found, printed = _load(new_barebones)
    assert not found['imported'], printed

    # What 'import *' means to an editor
    offered = set()
    for node in ast.walk(ast.parse(_read(new_barebones.toshy_dir, 'toshy_config.py'))):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.col_offset == 0:
            offered.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)) and node.col_offset == 0:
            offered.update((alias.asname or alias.name).split('.')[0] for alias in node.names)
        elif isinstance(node, ast.Assign) and node.col_offset == 0:
            offered.update(name.id for target in node.targets for name in ast.walk(target) if isinstance(name, ast.Name))
    offered = {name for name in offered if not name.startswith('_') and name != '*'}
    assert {'UC', 'ST', 'notify_context', 'isDoubleTap', 'cnfg', 'DESKTOP_ENV', 'MACHINE_ID', 'ntfy'} <= offered
    assert offered <= set(found['names']), sorted(offered - set(found['names']))
    assert {'C', 'Key', 'keymap', 'modmap', 'matchProps', 'MultiTap', 'timeouts'} <= set(found['names'])

    _write(path, ''.join(lines[2:]))
    status, found, printed = _load(new_barebones)
    assert (status, found['keymaps']) == (0, [EXAMPLE, DIAGNOSTICS]), printed


# End of file #
