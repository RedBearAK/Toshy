#!/usr/bin/env python3
"""
tests/test_app_folder_install.py

What an install puts into the user's folder '~/.config/toshy', and what an update does with it,
in a scratch home, with the installer's own backup, copy and login entry steps (the home and the
stand-ins are those of 'tests/test_login_entries_after_copy.py').

- An install of this checkout holds the config file, the preferences, a README, the folder 'app'
  with the same files as in the repository and 'bootstrap.sh', the link 'scripts -> app/scripts',
  and nothing else. Every address '~/.config/toshy/app/scripts/...' in the units, login entries and
  scripts leads to a file, and so do the paths that the two README files name.
- An update from a small older layout, and a second update: the user's customizations,
  preferences, other files and the folder itself stay, the login entries lead to files, and each
  backup is complete. Toshy's own link is a link in the backup; any other link to a folder is
  backed up with what it leads to.
- An update from the older layout removes every name that such a version had there, and says so.
  In a folder of the new layout the same names are the user's.
- 'README' is Toshy's name, whatever the user has there. In an older layout, '.git' goes when it came
  from a clone of Toshy; any other stays.
- A program that has the preferences open, also in the middle of a write, keeps the same file.
- The new config file comes after the new program files and after the old venv is gone.
- A backup of either layout can be put back as the README says, and an install after it works.
- A config file that could be written only in part is not used. What a killed run left is removed.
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
    CONFIG_ENTRY, DB_NAME, KICKSTART_ENTRY, _everything_in, _Update, _write, installer)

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


def _assert_new_layout(update, users_names=()):
    toshy_dir = update.toshy_dir
    assert set(os.listdir(toshy_dir)) == NEW_LAYOUT | set(users_names), sorted(os.listdir(toshy_dir))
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
    with_venv = _tree(toshy_dir)
    before = {name: found for name, found in with_venv.items() if not name.startswith('.venv/')}
    assert 'my snippets/terminals.py' in before and len(before) >= 9, sorted(before)
    assert len(before) < len(with_venv), sorted(before)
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
        # The installer makes this one executable, for KDE 4
        entry_name = os.path.join('desktop-files', CONFIG_ENTRY)
        expected[entry_name] = (expected[entry_name][0], True)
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
                addresses.update(re.findall(r'\.config/toshy/app/(scripts/[\w./-]*\w)', '\n'.join(lines)))
        assert {'scripts/bin', 'scripts/tshysvc-config', 'scripts/toshy-runtime-env.sh'} <= addresses, addresses
        assert [name for name in sorted(addresses) if not os.path.exists(os.path.join(app_dir, name))] == []
        commands = re.findall(r'"\$\{TOSHY_BIN\}/([\w.-]+)"', _read(app_dir, 'scripts', 'toshy-bincommands-setup.sh'))
        missing = [name for name in commands if not os.access(os.path.join(app_dir, 'scripts/bin', name), os.X_OK)]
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
        inode = os.stat(update.toshy_dir).st_ino
        assert update.run('install') == 'next step', update.output.getvalue()
        _assert_new_layout(update, ['my notes.txt', 'my snippets'])
        assert os.stat(update.toshy_dir).st_ino == inode
        assert _read(update.toshy_dir, 'my notes.txt') == 'mine as well\n'
        assert os.path.islink(os.path.join(update.toshy_dir, 'my snippets'))
        # A folder 'app' of the user is only in the backup
        assert not os.path.lexists(os.path.join(update.toshy_dir, 'app', 'of the user.txt'))
        first_backup = _set_backup_aside(update)
        assert _tree(first_backup) == old_tree
        assert os.path.isdir(os.path.join(first_backup, 'scripts'))
        assert not os.path.islink(os.path.join(first_backup, 'scripts'))
        assert not os.path.lexists(os.path.join(first_backup, '.venv'))

        # The new layout with files of the user, one of them inside 'app', and the venv
        users_files = ('my notes.txt', 'old configs/spring/toshy_config.py', '__pycache__/own_terminals.pyc')
        for name in users_files + ('app/toshy_common/logger.py',):
            _write(os.path.join(update.toshy_dir, name), f"changed by hand: '{name}'\n")
        os.symlink('old configs', os.path.join(update.toshy_dir, 'link to a folder'))
        before = _tree(update.toshy_dir)
        _write(os.path.join(update.toshy_dir, '.venv', 'pyvenv.cfg'), 'home = /usr/bin\n')
        update.new_run()
        assert update.run('user files') == 'next step', update.output.getvalue()
        _assert_new_layout(update, ['my notes.txt', 'my snippets', 'old configs', '__pycache__', 'link to a folder'])
        for name in users_files:
            assert _read(update.toshy_dir, name) == f"changed by hand: '{name}'\n"
        assert os.stat(update.toshy_dir).st_ino == inode
        assert not os.path.lexists(os.path.join(update.toshy_dir, 'app', 'toshy_common', 'logger.py'))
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


# Each a file or folder that some release or the main branch had beside the config file: 'lib' and
# 'toshy_gui.py' until 2025-07, 'desktop' until 2026-12, 'desktop-files' on the main branch after that
OLDER_NAMES = {
    '__pycache__/toshy_tray.cpython-312.pyc', 'assets/icon.svg', 'cinnamon-extension/extension.js',
    'cosmic-dbus-service/service.py', 'default-toshy-config/toshy_config.py', 'desktop/Toshy_Tray.desktop',
    'desktop-files/Toshy_Tray.desktop', 'kde-kwin-dbus-service/service.py', 'kde-kwin-script/kde6/main.js',
    'kwin-dbus-service/service.py', 'kwin-script/kde6/main.js', 'lib/env.py', 'polo-dbus-service/service.py',
    'polo-provider/provider.py', 'pyrightconfig.json', 'ruff.toml', 'screenshot_shortcuts_config_example.py',
    'scripts/bin/toshy-tray.sh', 'systemd-user-service-units/toshy-config.service', 'toshy_common/logger.py',
    'toshy_gui/main_gtk4.py', 'toshy_gui.py', 'toshy_layout_selector.py', 'toshy_tray.py',
    'wlroots-dbus-service/service.py', 'wlroots-dev/notes.txt',
}


def test_every_name_of_an_older_layout_goes_and_the_users_stay():
    with _Update(config_entry_wanted=True) as update:
        for name in OLDER_NAMES:
            _write(os.path.join(update.toshy_dir, name), f"old: '{name}'\n")
        users = {'my assets/icon.svg', 'own_terminals.py', 'toshy_config.py.old', '.git/HEAD', 'libs/terminals.py'}
        for name in users:
            _write(os.path.join(update.toshy_dir, name), f"mine: '{name}'\n")
        assert update.run('install') == 'next step', update.output.getvalue()
        _assert_new_layout(update, {name.split('/')[0] for name in users})
        assert all(_read(update.toshy_dir, name) == f"mine: '{name}'\n" for name in users)
        backup_dir = installer.cnfg.config_backup_dir_path
        assert all(os.path.isfile(os.path.join(backup_dir, name)) for name in OLDER_NAMES | users)
        listed = re.search(r'These from an older version were removed .*:\n\t(.*)\n', update.output.getvalue()).group(1)
        assert set(listed.split(', ')) == {name.split('/')[0] for name in OLDER_NAMES}


def test_the_same_names_in_the_new_layout_are_the_users():
    with _Update(config_entry_wanted=True) as update:
        assert update.run('install') == 'next step', update.output.getvalue()
        _set_backup_aside(update)
        users = {name for name in OLDER_NAMES if name.split('/')[0] not in ('scripts', 'toshy_tray.py')}
        for name in users:
            _write(os.path.join(update.toshy_dir, name), f"mine: '{name}'\n")
        printed_before = len(update.output.getvalue())
        update.new_run()
        assert update.run('install') == 'next step', update.output.getvalue()
        _assert_new_layout(update, {name.split('/')[0] for name in users})
        assert all(_read(update.toshy_dir, name) == f"mine: '{name}'\n" for name in users)
        assert 'older version were removed' not in update.output.getvalue()[printed_before:]


def test_a_readme_of_the_user_gives_way():
    """A folder of that name, a link to one that leads out, and a file, in both layouts"""
    for kind in ('folder', 'link', 'file'):
        with _Update(config_entry_wanted=True) as update:
            readme, outside = os.path.join(update.toshy_dir, 'README'), os.path.join(update.root, 'texts')
            _write(os.path.join(outside, 'todo.txt'), 'mine\n')
            for layout in ('older', 'new'):
                if os.path.lexists(readme):
                    os.unlink(readme)
                if kind == 'folder':
                    shutil.copytree(outside, readme)
                elif kind == 'link':
                    os.symlink(outside, readme)
                else:
                    _write(readme, 'mine\n')
                assert update.run('install') == 'next step', (kind, layout, update.output.getvalue())
                _assert_new_layout(update)
                assert _read(readme) == "stand-in for 'config-folder-README'\n", (kind, layout)
                assert not os.path.islink(readme) and _read(outside, 'todo.txt') == 'mine\n', (kind, layout)
                saved = os.path.join(installer.cnfg.config_backup_dir_path, 'README')
                assert _read(saved if kind == 'file' else os.path.join(saved, 'todo.txt')) == 'mine\n', (kind, layout)
                _set_backup_aside(update, 'toshy_20240506_07080' + str(len(layout)))
                update.new_run()


GIT_CONFIG = """\
[core]
	repositoryformatversion = 0
	bare = false
[remote "origin"]
	fetch = +refs/heads/*:refs/remotes/origin/*
	url = {url}
[branch "main"]
	remote = origin
"""
TOSHYS_GIT = [GIT_CONFIG.format(url=url) for url in (
    'https://github.com/RedBearAK/toshy.git', 'https://github.com/redbearak/Toshy', 'git@github.com:RedBearAK/toshy.git',
    'ssh://git@github.com/RedBearAK/Toshy.git/')]
USERS_GIT = [
    GIT_CONFIG.format(url='git@github.com:somebody/dotfiles.git'),
    GIT_CONFIG.format(url='https://github.com/RedBearAK/toshy-themes.git'),
    GIT_CONFIG.format(url='https://github.com/NotRedBearAK/toshy.git'),
    GIT_CONFIG.format(url='~/dotfiles') + '[submodule "toshy"]\n\turl = https://github.com/RedBearAK/toshy.git\n',
    '[core]\n\tbare = false\n', '', None, 'no permission', 'in the new layout']


@pytest.mark.parametrize('git_config', TOSHYS_GIT + USERS_GIT)
def test_git_folder_of_a_toshy_clone_goes_and_others_stay(git_config):
    with _Update(config_entry_wanted=True) as update:
        git_dir = os.path.join(update.toshy_dir, '.git')
        if git_config == 'in the new layout':
            assert update.run('install') == 'next step', update.output.getvalue()
            _set_backup_aside(update)
            update.new_run()
        _write(os.path.join(git_dir, 'HEAD'), 'ref: refs/heads/main\n')
        if git_config is not None:
            text = git_config if git_config not in ('no permission', 'in the new layout') else TOSHYS_GIT[0]
            _write(os.path.join(git_dir, 'config'), text)
        toshys = git_config in TOSHYS_GIT
        if git_config == 'no permission':       # the backup refuses such a file, so only the check itself
            os.chmod(os.path.join(git_dir, 'config'), 0)
            assert installer.is_git_folder_of_toshy(git_dir) is False
            return
        assert update.run('install') == 'next step', update.output.getvalue()
        _assert_new_layout(update, [] if toshys else ['.git'])
        assert os.path.isfile(os.path.join(installer.cnfg.config_backup_dir_path, '.git', 'HEAD'))


def test_open_preferences_stay_the_same_file():
    with _Update(config_entry_wanted=True) as update:
        db_path = os.path.join(update.toshy_dir, DB_NAME)
        inode = os.stat(db_path).st_ino
        insert = 'INSERT INTO config_preferences VALUES (?, ?)'
        reader = sqlite3.connect(db_path)
        writer = sqlite3.connect(db_path)
        try:
            assert reader.execute('SELECT count(*) FROM config_preferences').fetchone() == (3,)
            writer.execute(insert, ('capslock_mode', 'cmd'))        # begins a write
            assert update.run('install') == 'next step', update.output.getvalue()
            writer.executemany(insert, [('start_splash', 'False'), ('gui_theme_mode', 'dark')])
            writer.commit()
            assert reader.execute('SELECT count(*) FROM config_preferences').fetchone() == (6,)
        finally:
            reader.close()
            writer.close()
        assert os.stat(db_path).st_ino == inode
        with contextlib.closing(sqlite3.connect(db_path)) as cnxn:
            assert cnxn.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
            assert cnxn.execute("SELECT value FROM config_preferences WHERE name = 'gui_theme_mode'").fetchall() == [
                ('dark',)]


def test_new_config_comes_after_what_it_needs(monkeypatch):
    with _Update(config_entry_wanted=True) as update:
        toshy_dir, seen = update.toshy_dir, []

        def state():
            config_text = _read(toshy_dir, 'toshy_config.py')       # there at every moment
            return ('new' if '# new default' in config_text else 'old',
                    os.path.isfile(os.path.join(toshy_dir, 'app', 'toshy_tray.py')),
                    os.path.lexists(os.path.join(toshy_dir, '.venv')))

        def watched(real_call):
            def call(*args, **kwargs):
                seen.append(state())
                result = real_call(*args, **kwargs)
                seen.append(state())
                return result
            return call

        for name in ('rename', 'replace', 'symlink', 'mkdir'):
            monkeypatch.setattr(os, name, watched(getattr(os, name)))
        assert update.run('install') == 'next step', update.output.getvalue()
        monkeypatch.undo()
        assert seen[0] == ('old', False, True) and seen[-1] == ('new', True, False), seen
        # New files are never beside the old venv, and the new config is never without the new files
        assert {row for row in seen if row[0] == 'new'} == {('new', True, False)}, seen
        assert {row for row in seen if row[1]} == {('old', True, False), ('new', True, False)}, seen


@pytest.mark.parametrize('layout', ['older', 'new'])
def test_a_whole_backup_can_be_put_back(layout):
    with _Update(config_entry_wanted=True) as update:
        if layout == 'older':
            _older_layout(update)
            users_names = ['my notes.txt', 'my snippets']
        else:
            assert update.run('install') == 'next step', update.output.getvalue()
            _set_backup_aside(update)
            _write(os.path.join(update.toshy_dir, 'my notes.txt'), 'mine\n')
            users_names = ['my notes.txt']
        shutil.rmtree(os.path.join(update.toshy_dir, '.venv'), ignore_errors=True)
        before = _tree(update.toshy_dir)
        update.new_run()
        assert update.run('install') == 'next step', update.output.getvalue()
        backup_dir = _set_backup_aside(update, 'toshy_20240607_080910')

        # As the README in the folder says
        assert 'move this folder away first' in _read(SHIPPED_DIR, 'config-folder-README')
        os.rename(update.toshy_dir, os.path.join(update.root, 'moved away'))
        subprocess.run(['cp', '-a', backup_dir, update.toshy_dir], check=True, timeout=30)
        assert _tree(update.toshy_dir) == before
        assert os.path.islink(os.path.join(update.toshy_dir, 'scripts')) == (layout == 'new')
        update.new_run()
        assert update.run('install') == 'next step', update.output.getvalue()
        _assert_new_layout(update, users_names)


def test_partly_written_config_file_is_not_used():
    with _Update(config_entry_wanted=True) as update:
        _older_layout(update)
        before = _everything_in(update.toshy_dir)

        def disk_full_after_a_line(file_path, config_text):
            _write(file_path, config_text.splitlines()[0])
            raise OSError(errno.ENOSPC, 'No space left on device', file_path)

        update.saved['write_config_text'] = installer.write_config_text
        installer.write_config_text = disk_full_after_a_line
        assert update.run('install') == 1, update.output.getvalue()
        assert 'No space left on device' in update.output.getvalue(), update.output.getvalue()
        assert _everything_in(update.toshy_dir) == before

        # The next run, with what a killed one may leave
        _write(os.path.join(update.toshy_dir, '.update-in-progress', 'app', 'toshy_tray.py'), '# half of it\n')
        _write(os.path.join(update.toshy_dir, '.update-in-progress', 'old', '.venv', 'bin', 'python'), '')
        installer.write_config_text = update.saved['write_config_text']
        _set_backup_aside(update)
        update.new_run()
        assert update.run('install') == 'next step', update.output.getvalue()
        _assert_new_layout(update, ['my notes.txt', 'my snippets'])
        assert '# tray\n' == _read(update.toshy_dir, 'app', 'toshy_tray.py')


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
