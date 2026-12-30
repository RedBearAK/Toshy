#!/usr/bin/env python3
"""
tests/test_autostart_folders.py

Toshy's login entries go to every folder that the user's desktop may read them from:
'~/.config/autostart' always, '$XDG_CONFIG_HOME/autostart' when that is another folder (Q4OS sets
the variable to '~/.configtde' in its Trinity session only), and '~/.configtde/autostart' when it
is there. The Python and the shell definition name the same folders for the same variable. The
installer, the tray menu and preferences apps, and the systemd scripts write to all of them and
clear all of them, and touch nothing else there.
"""
__version__ = '20261229'

import os
import sys
import types
import shutil
import sqlite3
import builtins
import tempfile
import contextlib
import subprocess

import pytest

sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir     # noqa: E402
from toshy_common import autostart_manager                       # noqa: E402
from toshy_common.autostart_folders import autostart_folders      # noqa: E402

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
_import_runtime_dir = tempfile.mkdtemp(prefix='toshy-autostart-folders-test-runtime-')
os.environ['XDG_RUNTIME_DIR'] = _import_runtime_dir
import setup_toshy as installer     # noqa: E402
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix
shutil.rmtree(_import_runtime_dir, ignore_errors=True)

SHELL_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-autostart-folders.sh')
TRAY, CONFIG, KICKSTART = ('Toshy_Tray.desktop', 'Toshy_Config_Autostart.desktop',
                           'Toshy_Systemd_Service_Kickstart.desktop')
IMPORT_VARS = 'Toshy_Import_Vars.desktop'
FOREIGN = {'q4os-welcome-screen.desktop', 'Toshy_notes.txt'}


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home folder with '~/.config/autostart', where 'home_dir', HOME and the preferences of the
    installer point; no XDG_CONFIG_HOME"""
    home = tmp_path / 'home of a user'
    (home / '.config' / 'autostart').mkdir(parents=True)
    (home / '.config' / 'toshy').mkdir()
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.delenv('XDG_CONFIG_HOME', raising=False)
    monkeypatch.setattr(installer, 'home_dir', str(home))
    monkeypatch.setattr(installer, 'autostart_dir_path', str(home / '.config' / 'autostart'))
    cnfg = installer.InstallerSettings()
    cnfg.toshy_dir_path = str(home / '.config' / 'toshy')
    monkeypatch.setattr(installer, 'cnfg', cnfg, raising=False)
    return home


def _shell_folders(home, config_home):
    env = {'HOME': str(home), 'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8'}
    if config_home is not None:
        env['XDG_CONFIG_HOME'] = config_home
    result = subprocess.run(['/bin/bash', '-c', 'source "$1"; toshy_autostart_folders; '
                             'printf "%s\\0" "${TOSHY_AUTOSTART_FOLDERS[@]}"', 'bash', SHELL_PATH],
                            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=30)
    assert (result.returncode, result.stderr) == (0, b''), result
    return result.stdout.decode().split('\0')[:-1]


def _entries(folder):
    return {name for name in os.listdir(folder) if name.startswith('Toshy_') and name not in FOREIGN}


def _make_foreign_files(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name in FOREIGN:
        (folder / name).write_text('not from the installer\n')


# ---- Which folders ----------------------------------------------------------

@pytest.mark.parametrize('config_home, others', [
    (None,                          []),
    ('',                            []),
    ('.configtde',                  []),            # relative: to be ignored, says the XDG standard
    ('~/.configtde',                []),            # never expanded by a shell: relative too
    ('{home}/.config',              []),
    ('{home}/.config/',             []),
    ('{home}/.config//',            []),
    ('{home}/./.config',            []),
    ('{home}/link-to-config',       []),
    ('{home}/.configtde',           ['{home}/.configtde/autostart']),
    ('{home}/.configtde/',          ['{home}/.configtde/autostart']),
    ('{home}/not there/yet',        ['{home}/not there/yet/autostart']),
    ('{home}/a-file',               ['{home}/a-file/autostart']),
    ('{home}/snap/foot/42/.config', []),
    ('{home}/link-to-snap/foot/7',  []),
    ('{home}/.var/app/org.wezfurlong.wezterm/config', []),
    ('{home}/snapshots',            ['{home}/snapshots/autostart']),
    ('{home}/.var/application',     ['{home}/.var/application/autostart']),
])
def test_folders_for_each_value_in_python_and_shell(home, config_home, others):
    (home / 'link-to-config').symlink_to(home / '.config')
    (home / 'snap').mkdir()
    (home / 'link-to-snap').symlink_to(home / 'snap')
    (home / 'a-file').write_text('in the way\n')
    environ = {}
    if config_home is not None:
        config_home = environ['XDG_CONFIG_HOME'] = config_home.format(home=home)
    expected = [str(home / '.config' / 'autostart'), *(other.format(home=home) for other in others)]
    assert autostart_folders(str(home), environ) == expected
    assert _shell_folders(home, config_home) == expected


@pytest.mark.parametrize('config_home', [None, '{home}/.configtde', '{home}/.config', '{home}/elsewhere'])
def test_trinity_folder_counts_once_when_it_is_there(home, config_home):
    (home / '.configtde' / 'autostart').mkdir(parents=True)
    config_home = config_home and config_home.format(home=home)
    folders = autostart_folders(str(home), {'XDG_CONFIG_HOME': config_home} if config_home else {})
    expected = {str(home / name / 'autostart') for name in ('.config', '.configtde')}
    if config_home and config_home.endswith('elsewhere'):
        expected.add(str(home / 'elsewhere' / 'autostart'))
    assert len(folders) == len(expected) and set(folders) == expected, folders
    assert _shell_folders(home, config_home) == folders


# ---- The installer ----------------------------------------------------------

def _install_entries():
    installer.autostart_systemd_kickstarter()
    installer.autostart_config_nonsystemd()
    installer.autostart_tray_icon()


def _store_preferences(home, **preferences):
    db_path = home / '.config' / 'toshy' / 'toshy_user_preferences.sqlite'
    with contextlib.closing(sqlite3.connect(str(db_path))) as cnxn:
        cnxn.execute('CREATE TABLE config_preferences (name TEXT, value TEXT)')
        cnxn.executemany('INSERT INTO config_preferences VALUES (?, ?)',
                         [('optspec_layout', 'US'), *((name, str(value)) for name, value in preferences.items())])
        cnxn.commit()


def test_install_writes_to_both_folders(home, monkeypatch):
    monkeypatch.setenv('XDG_CONFIG_HOME', str(home / '.configtde'))
    _install_entries()
    for folder in (home / '.config' / 'autostart', home / '.configtde' / 'autostart'):
        assert _entries(folder) == {TRAY, CONFIG, KICKSTART}, folder
        assert os.readlink(folder / TRAY) == str(home / '.local' / 'share' / 'applications' / TRAY)


def test_without_the_variable_only_the_usual_folder(home):
    _install_entries()
    assert _entries(home / '.config' / 'autostart') == {TRAY, CONFIG, KICKSTART}
    assert sorted(os.listdir(home)) == ['.config']


def test_folder_that_cannot_be_used_does_not_stop_the_install(home, monkeypatch, capsys):
    (home / '.configtde').write_text('a file in the way\n')
    monkeypatch.setenv('XDG_CONFIG_HOME', str(home / '.configtde'))
    _install_entries()
    assert _entries(home / '.config' / 'autostart') == {TRAY, CONFIG, KICKSTART}
    assert (home / '.configtde').read_text() == 'a file in the way\n'
    printed = ''.join(capsys.readouterr())
    assert 'Problem while setting up tray icon autostart' in printed, printed
    assert str(home / '.configtde' / 'autostart' / CONFIG) in installer.cnfg.login_start_line


@pytest.mark.parametrize('variable_known', [True, False])
def test_update_leaves_a_switched_off_tray_off_in_both(home, monkeypatch, variable_known):
    """Also when it was switched off where the second folder was not known"""
    for config_name in ('.config', '.configtde'):
        _make_foreign_files(home / config_name / 'autostart')
        (home / config_name / 'autostart' / TRAY).symlink_to('/an/earlier/install')
    if variable_known:
        monkeypatch.setenv('XDG_CONFIG_HOME', str(home / '.configtde'))
    _store_preferences(home, autoload_tray_icon=False, autostart_config_nonsystemd=False, start_splash=True)
    _install_entries()
    for config_name in ('.config', '.configtde'):
        assert set(os.listdir(home / config_name / 'autostart')) == {KICKSTART, *FOREIGN}, config_name
    assert installer.cnfg.autostart_tray_icon is False


def test_update_with_the_tray_off_touches_nothing_without_a_second_folder(home):
    (home / '.config' / 'autostart' / TRAY).write_text('made by the user\n')
    _store_preferences(home, autoload_tray_icon=False)
    installer.autostart_tray_icon()
    assert (home / '.config' / 'autostart' / TRAY).read_text() == 'made by the user\n'


def test_uninstall_finds_and_removes_the_entries_of_both(home, monkeypatch):
    monkeypatch.setenv('XDG_CONFIG_HOME', str(home / '.configtde'))
    for config_name in ('.config', '.configtde'):
        _make_foreign_files(home / config_name / 'autostart')
    _install_entries()
    monkeypatch.delenv('XDG_CONFIG_HOME')       # as over ssh
    found = {path for path in installer.toshy_pieces_in_home() if path.endswith(TRAY)}
    assert found == {str(home / name / 'autostart' / TRAY) for name in ('.config', '.configtde')}
    for name in (KICKSTART, CONFIG, TRAY):
        assert installer.remove_autostart_entry(name, name) is True
    for config_name in ('.config', '.configtde'):
        assert set(os.listdir(home / config_name / 'autostart')) == FOREIGN, config_name


def test_polo_entry_is_a_copy_in_the_other_folder(home, monkeypatch, capsys):
    """Polo wants a real file, and only one with the content Toshy installs counts"""
    polo_helper = installer.polo_helper
    monkeypatch.setattr(polo_helper, 'cnfg', installer.cnfg)
    monkeypatch.setattr(polo_helper, 'autostart_dir_path', installer.autostart_dir_path)
    monkeypatch.setattr(polo_helper, 'ensure_XDG_autostart_dir_exists', installer.ensure_XDG_autostart_dir_exists)
    monkeypatch.setenv('XDG_CONFIG_HOME', str(home / '.configtde'))
    entry_name = polo_helper.polo_autostart_file_name
    shipped = home / '.config' / 'toshy' / 'app' / 'desktop-files' / entry_name
    shipped.parent.mkdir(parents=True)
    shipped.write_text('[Desktop Entry]\nExec=/a/root-owned/helper\n')
    main_path, other_path = (home / name / 'autostart' / entry_name for name in ('.config', '.configtde'))
    _make_foreign_files(other_path.parent)
    other_path.symlink_to('/an/older/entry')

    assert polo_helper.polo_write_autostart_entry() == ('written', '')
    polo_helper.polo_sync_other_autostart_entries()
    assert not other_path.is_symlink() and other_path.read_text() == shipped.read_text()
    main_path.write_text('changed by somebody\n')
    polo_helper.polo_sync_other_autostart_entries()
    assert not other_path.exists() and main_path.exists()
    other_path.write_text(shipped.read_text())
    polo_helper.uninstall_polo_window_info()
    assert not main_path.exists() and set(os.listdir(other_path.parent)) == FOREIGN
    assert 'Problem' not in ''.join(capsys.readouterr())


# ---- The tray menu and the preferences apps ---------------------------------

def test_switches_act_on_both_folders(home, monkeypatch):
    runtime = types.SimpleNamespace(home_dir=str(home), program_dir='/program folder')
    folders = [home / name / 'autostart' for name in ('.config', '.configtde')]
    _make_foreign_files(folders[1])
    # On in the Trinity session, off and on again in another one, and off at last
    for config_home, enable in ((home / '.configtde', True), (None, False), (None, True),
                                (home / '.configtde', True), (home / '.config', False)):
        if config_home:
            monkeypatch.setenv('XDG_CONFIG_HOME', str(config_home))
        else:
            monkeypatch.delenv('XDG_CONFIG_HOME', raising=False)
        autostart_manager.set_tray_icon_autostart(enable, runtime)
        autostart_manager.set_config_autostart(enable, runtime)
        for folder in folders:
            assert _entries(folder) == ({TRAY, CONFIG} if enable else set()), (config_home, enable, folder)
    assert FOREIGN <= set(os.listdir(folders[1]))


# ---- The systemd scripts ----------------------------------------------------

@pytest.mark.parametrize('setup_name', ['toshy-systemd-setup.sh', 'toshy-systemd-setup-debug.sh'])
def test_systemd_scripts_write_to_and_clear_both(home, tmp_path, setup_name):
    program = make_program_dir(str(home / '.config' / 'toshy'))
    for name in ('systemd-user-service-units', 'desktop-files'):
        shutil.copytree(os.path.join(SHIPPED_DIR, name), os.path.join(program, name))
    bin_dir, local_bin = tmp_path / 'bin', home / '.local' / 'bin'
    bin_dir.mkdir()
    local_bin.mkdir(parents=True)
    for name in ('systemctl', 'sleep', 'journalctl', 'loginctl'):
        (bin_dir / name).write_text('#!/bin/sh\nexit 0\n')
        (bin_dir / name).chmod(0o755)
    scripts = os.path.join(SHIPPED_DIR, 'scripts', 'bin')
    os.symlink(os.path.join(scripts, 'toshy-systemd-remove.sh'), str(local_bin / 'toshy-systemd-remove'))
    env = {'PATH': f'{bin_dir}:/usr/bin:/bin', 'HOME': str(home), 'USER': 'toshytester', 'LANG': 'C.UTF-8'}
    folders = [home / name / 'autostart' for name in ('.config', '.configtde')]

    def run(name, **more_env):
        result = subprocess.run(['/bin/bash', os.path.join(scripts, name)], env=dict(env, **more_env), cwd=str(tmp_path),
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        # The debug script counts what is missing in this small install, and ends with 1 for it
        assert result.returncode == 0 or 'debug' in name, result.stdout.decode()

    run(setup_name, XDG_CONFIG_HOME=str(home / '.configtde'))
    assert [_entries(folder) for folder in folders] == [{IMPORT_VARS}, {IMPORT_VARS}]
    _make_foreign_files(folders[1])
    run('toshy-systemd-remove.sh')              # without the variable, as over ssh
    assert [_entries(folder) for folder in folders] == [set(), set()]
    assert set(os.listdir(folders[1])) == FOREIGN


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-q']))


# End of file #
