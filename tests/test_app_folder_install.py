#!/usr/bin/env python3
"""
tests/test_app_folder_install.py

What an install puts into the user's folder '~/.config/toshy', and what an update does with it,
in a scratch home, with the installer's own backup, copy and login entry steps (the home and the
stand-ins are those of 'tests/test_login_entries_after_copy.py').

- An install of this checkout holds the config file, the preferences, a README, the folder 'app'
  with the same files as in the repository and 'bootstrap.sh', the link 'scripts -> app/scripts',
  and nothing else. Every address '~/.config/toshy/scripts/...' in the units, login entries and
  scripts leads to a file, and so do the paths that the two README files name.
- An update from a small older layout, and a second update: the user's customizations and
  preferences stay, the login entries lead to files, and each backup is complete. Toshy's own link
  is a link in the backup; any other link to a folder is backed up with what it leads to.
- The command that the installer prints after a failed copy puts a backup of either layout back,
  also over files that are there, and an install after it works.
- A config file that could be written only in part is removed.
- The default configs find 'toshy_common' in 'app' beside them. A config file from an older version,
  which looks beside itself, finds it through PYTHONPATH.
"""
__version__ = '20261226'

import os
import re
import sys
import errno
import shutil
import sqlite3
import contextlib
import subprocess

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR, make_program_dir, program_dir     # noqa: E402
from tests.test_login_entries_after_copy import (                                           # noqa: E402
    CONFIG_ENTRY, DB_NAME, KICKSTART_ENTRY, _disk_full_after_some_files, _Update, _with_shutil, _write, installer)

NEW_LAYOUT = {'app', 'scripts', 'README', 'toshy_config.py', DB_NAME}
USERS_SLICE = "my_terms = ['foot', 'kitty', 'st']"
FIRST_BACKUP = 'toshy_20240506_070809'


def _read(*parts):
    with open(os.path.join(*parts), encoding='utf-8') as file:
        return file.read()


def _tree(folder):
    """{path inside 'folder': (content, may be run)}, links followed, without '__pycache__'"""
    found = {}
    for place, folders, names in os.walk(folder, followlinks=True):
        folders[:] = [name for name in folders if name != '__pycache__']
        for name in names:
            path = os.path.join(place, name)
            with open(path, 'rb') as file:
                found[os.path.relpath(path, folder)] = (file.read(), os.access(path, os.X_OK))
    return found


def _saved_layout_pref(toshy_dir):
    with contextlib.closing(sqlite3.connect(os.path.join(toshy_dir, DB_NAME))) as cnxn:
        return cnxn.execute("SELECT value FROM config_preferences WHERE name = 'optspec_layout'").fetchall()


def _set_backup_aside(update, name=FIRST_BACKUP):
    """The last run's backup under an earlier time, as the next run may come within the same second"""
    backup_dir = os.path.join(update.home, '.config', 'toshy_config_backups', name)
    os.rename(installer.cnfg.config_backup_dir_path, backup_dir)
    return backup_dir


def _assert_new_layout(update):
    toshy_dir = update.toshy_dir
    assert set(os.listdir(toshy_dir)) == NEW_LAYOUT, sorted(os.listdir(toshy_dir))
    assert os.readlink(os.path.join(toshy_dir, 'scripts')) == 'app/scripts'
    config_text = _read(toshy_dir, 'toshy_config.py')
    assert '# old\n' not in config_text and USERS_SLICE in config_text
    assert _saved_layout_pref(toshy_dir) == [('US',)]
    entries_dir = os.path.join(os.path.realpath(toshy_dir), 'app', 'desktop-files')
    assert update.entries() == {name: os.path.join(entries_dir, name) for name in (KICKSTART_ENTRY, CONFIG_ENTRY)}


def _older_layout(update):
    """More of an older layout, with files of the user: what the backup has to hold of it"""
    toshy_dir = update.toshy_dir
    for name, text in (('scripts/bin/toshy-tray.sh', '#!/bin/bash\necho tray\n'), ('scripts/tshysvc-config', 'old\n'),
                       ('toshy_common/logger.py', "__version__ = '20250102'\n"), ('app/of the user.txt', 'mine\n'),
                       ('my notes.txt', 'mine as well\n')):
        _write(os.path.join(toshy_dir, name), text)
    os.chmod(os.path.join(toshy_dir, 'scripts/bin/toshy-tray.sh'), 0o755)
    _write(os.path.join(update.root, 'dotfiles', 'snippets', 'terminals.py'), 'names = []\n')
    os.symlink(os.path.join(update.root, 'dotfiles', 'snippets'), os.path.join(toshy_dir, 'my snippets'))
    before = _tree(toshy_dir)
    assert 'my snippets/terminals.py' in before and len(before) >= 9, sorted(before)
    _write(os.path.join(toshy_dir, '.venv', 'pyvenv.cfg'), 'home = /usr/bin\n')
    return before


def test_install_of_this_checkout_holds_these_files():
    with _Update(config_entry_wanted=True) as update:
        installer.this_file_dir = REPO_DIR
        assert update.run('install') == 'next step', update.output.getvalue()
        _assert_new_layout(update)
        toshy_dir, app_dir = update.toshy_dir, program_dir(update.toshy_dir)
        assert app_dir == os.path.join(toshy_dir, 'app')

        expected = _tree(SHIPPED_DIR)
        assert 'scripts/bootstrap.sh' not in expected and len(expected) > 250, len(expected)
        expected['scripts/bootstrap.sh'] = _tree(os.path.join(REPO_DIR, 'scripts'))['bootstrap.sh']
        installed = _tree(app_dir)
        assert set(installed) == set(expected), sorted(set(installed) ^ set(expected))
        assert [name for name in expected if installed[name] != expected[name]] == []
        assert installed['scripts/bootstrap.sh'][1], 'toshy-reinstall runs it'
        assert _read(toshy_dir, 'README') == _read(SHIPPED_DIR, 'config-folder-README')

        # The address that everything outside of 'app' uses
        addresses = set()
        for name, (content, _runs) in installed.items():
            if name.endswith(('.service', '.desktop', '.sh')) or '/tshysvc-' in name:
                lines = [line for line in content.decode('utf-8').splitlines() if not line.lstrip().startswith('#')]
                addresses.update(re.findall(r'\.config/toshy/(scripts/[\w./-]*\w)', '\n'.join(lines)))
        assert {'scripts/bin', 'scripts/tshysvc-config', 'scripts/toshy-runtime-env.sh'} <= addresses, addresses
        assert [name for name in sorted(addresses) if not os.path.exists(os.path.join(toshy_dir, name))] == []
        commands = re.findall(r'"\$\{TOSHY_BIN\}/([\w.-]+)"', _read(app_dir, 'scripts', 'toshy-bincommands-setup.sh'))
        missing = [name for name in commands if not os.access(os.path.join(toshy_dir, 'scripts/bin', name), os.X_OK)]
        assert len(commands) > 30 and missing == [], (len(commands), missing)

        # What a user copies out of the two texts
        for text_path in ('README', 'app/default-toshy-config/DO_NOT_EDIT_THESE_FILES_README'):
            sources = re.findall(r'^cp ~/\.config/toshy/(\S+) ~/\.config/toshy/toshy_config\.py$',
                                 _read(toshy_dir, text_path), re.MULTILINE)
            assert len(sources) == 2, (text_path, sources)
            assert all(os.path.isfile(os.path.join(toshy_dir, name)) for name in sources), (text_path, sources)


def test_update_from_an_older_layout_and_a_second_update():
    with _Update(config_entry_wanted=True) as update:
        old_tree = _older_layout(update)
        assert update.run('install') == 'next step', update.output.getvalue()
        _assert_new_layout(update)
        first_backup = _set_backup_aside(update)
        assert _tree(first_backup) == old_tree
        assert os.path.isdir(os.path.join(first_backup, 'scripts'))
        assert not os.path.islink(os.path.join(first_backup, 'scripts'))
        assert not os.path.lexists(os.path.join(first_backup, '.venv'))

        # The new layout with files of the user, one of them inside 'app', and the venv
        for name in ('my notes.txt', 'app/toshy_common/logger.py', 'old configs/spring/toshy_config.py'):
            _write(os.path.join(update.toshy_dir, name), f"changed by hand: '{name}'\n")
        os.symlink('old configs', os.path.join(update.toshy_dir, 'link to a folder'))
        before = _tree(update.toshy_dir)
        _write(os.path.join(update.toshy_dir, '.venv', 'pyvenv.cfg'), 'home = /usr/bin\n')
        update.new_run()
        assert update.run('user files') == 'next step', update.output.getvalue()
        _assert_new_layout(update)
        second_backup = installer.cnfg.config_backup_dir_path
        assert _tree(second_backup) == before
        assert not os.path.lexists(os.path.join(second_backup, '.venv'))
        assert os.readlink(os.path.join(second_backup, 'scripts')) == 'app/scripts'
        assert not os.path.islink(os.path.join(second_backup, 'link to a folder'))


@pytest.mark.parametrize('target', ['dotfiles', '../../dotfiles', 'app/scripts-of-mine', 'gone/for good'])
def test_a_scripts_link_of_the_user_is_backed_up_like_any_other(target):
    with _Update() as update:
        toshy_dir = update.toshy_dir
        for folder in (os.path.join(toshy_dir, 'dotfiles'), os.path.join(update.home, 'dotfiles'),
                       os.path.join(toshy_dir, 'app', 'scripts-of-mine')):
            _write(os.path.join(folder, 'some-command.sh'), f"in '{folder}'\n")
        link_path = os.path.join(toshy_dir, 'scripts')
        os.symlink(target, link_path)
        assert update.run('install') == 'next step', update.output.getvalue()
        saved = os.path.join(installer.cnfg.config_backup_dir_path, 'scripts')
        if target == 'gone/for good':
            assert os.readlink(saved) == target
        else:
            folder = os.path.normpath(os.path.join(toshy_dir, target))
            assert not os.path.islink(saved) and _read(saved, 'some-command.sh') == f"in '{folder}'\n"
        assert os.readlink(link_path) == 'app/scripts'


def _run_printed_command(update):
    command = re.findall(r'^    (mkdir -p .*)$', update.output.getvalue(), re.MULTILINE)[-1]
    result = subprocess.run(['sh', '-c', command], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            universal_newlines=True, timeout=30)
    assert (result.returncode, result.stdout) == (0, ''), command


@pytest.mark.parametrize('there', ['what the failed copy left', 'a whole install', 'an install without config'])
def test_backup_of_the_new_layout_can_be_put_back(there):
    with _Update(config_entry_wanted=True) as update:
        assert update.run('install') == 'next step', update.output.getvalue()
        _set_backup_aside(update)
        _write(os.path.join(update.toshy_dir, 'my notes.txt'), 'mine\n')
        before = _tree(update.toshy_dir)
        spare = os.path.join(update.root, 'spare')
        shutil.copytree(update.toshy_dir, spare, symlinks=True)

        update.new_run()
        assert _with_shutil('copytree', _disk_full_after_some_files, lambda: update.run('install')) == 1
        assert not os.path.lexists(os.path.join(update.toshy_dir, 'scripts'))
        if there != 'what the failed copy left':
            shutil.rmtree(update.toshy_dir)
            shutil.copytree(spare, update.toshy_dir, symlinks=True)
            _write(os.path.join(update.toshy_dir, 'app', 'toshy_tray.py'), '# half of it\n')
        if there == 'an install without config':
            os.unlink(os.path.join(update.toshy_dir, 'toshy_config.py'))
        _run_printed_command(update)
        assert _tree(update.toshy_dir) == before
        assert os.readlink(os.path.join(update.toshy_dir, 'scripts')) == 'app/scripts'

        _set_backup_aside(update, 'toshy_20240607_080910')
        update.new_run()
        assert update.run('install') == 'next step', update.output.getvalue()
        _assert_new_layout(update)


def test_partly_written_config_file_is_removed():
    with _Update(config_entry_wanted=True) as update:
        old_tree = _older_layout(update)

        def disk_full_after_a_line(file_path, config_text):
            _write(file_path, config_text.splitlines()[0])
            raise OSError(errno.ENOSPC, 'No space left on device', file_path)

        update.saved['write_config_text'] = installer.write_config_text
        installer.write_config_text = disk_full_after_a_line
        assert update.run('install') == 1, update.output.getvalue()
        printed = update.output.getvalue()
        assert 'Failed to write your customizations' in printed and 'No space left on device' in printed, printed
        assert not os.path.lexists(os.path.join(update.toshy_dir, 'toshy_config.py'))

        # Its folder 'scripts' goes where the new layout has a link, which is not there yet
        _run_printed_command(update)
        restored = _tree(update.toshy_dir)
        assert {name: restored[name] for name in old_tree} == old_tree
        installer.write_config_text = update.saved['write_config_text']
        _set_backup_aside(update)
        update.new_run()
        assert update.run('install') == 'next step', update.output.getvalue()
        _assert_new_layout(update)


CHILD_KEYMAPPER = """\
import sys
__config__ = sys.argv[1]
with open(__config__, encoding='utf-8') as config_file:
    exec(compile(config_file.read(), __config__, 'exec'))
"""


def _start_of_config(config_name):
    """The lines of a default config file that find its folder and Toshy's modules"""
    text = _read(SHIPPED_DIR, 'default-toshy-config', config_name)
    lines = re.findall(r'^(?:config_globals|current_folder_path) = .*\n|^sys\.path\.insert\(.*\n', text, re.MULTILINE)
    assert len(lines) == 4, lines
    return lines


@pytest.mark.parametrize('config_name', ['toshy_config.py', 'toshy_config_barebones.py'])
def test_config_files_find_toshy_common(tmp_path, config_name):
    toshy_dir = tmp_path / 'home of a tester' / '.config' / 'toshy'
    app_dir = make_program_dir(toshy_dir)
    _write(os.path.join(app_dir, 'toshy_common', 'toshy_folders.py'), '')
    _write(str(toshy_dir / 'own_terminals.py'), "names = ['foot', 'kitty', 'st']\n")
    ends = "import own_terminals, toshy_common.toshy_folders as found\nprint(found.__file__)\n"
    starts = _start_of_config(config_name)
    older_starts = [line for line in starts if "'app'" not in line]
    assert len(older_starts) == 3, starts
    found = os.path.join(app_dir, 'toshy_common', 'toshy_folders.py') + '\n'
    for label, lines, python_path, expected in (
            ('this version, by hand', starts, None, found), ('this version, from a launcher', starts, app_dir, found),
            ('older, by hand', older_starts, None, ''), ('older, from a launcher', older_starts, app_dir, found)):
        _write(str(toshy_dir / 'toshy_config.py'), 'import os, sys, inspect\n' + ''.join(lines) + ends)
        env = {'HOME': str(tmp_path), 'PATH': '/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE': '1'}
        if python_path:
            env['PYTHONPATH'] = python_path
        result = subprocess.run([sys.executable, '-c', CHILD_KEYMAPPER, str(toshy_dir / 'toshy_config.py')], cwd='/',
                                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                                timeout=60)
        assert result.stdout == expected, (label, result.stderr)
        assert bool(expected) or "No module named 'toshy_common'" in result.stderr, (label, result.stderr)


# End of file #
