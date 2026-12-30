#!/usr/bin/env python3
"""
tests/test_login_start_lines.py

What the installer's closing says about Toshy's start on a system without systemd. The login entry
step and the closings of all three install commands are the real ones, in a scratch home; the rest
is stood in for.

- Whether Toshy starts at login follows the stored preference, and what surely keeps it from that.
- These runs are not in a desktop session, so the installer starts nothing itself (that is
  'test_start_after_install.py') and names the command: for a terminal of the desktop session, or
  for after the next login with a permission change or the Polo helper waiting for that.
- A keymapper of this user that still runs is called the old version. The process list is a
  scratch one, never the machine's.
- With systemd, or an init system that is not known, the closing says none of it.
"""
__version__ = '20261228'

import os
import re
import sys
import shutil
import sqlite3
import contextlib

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import TESTS_DIR     # noqa: E402
sys.path.insert(0, TESTS_DIR)
import test_runtime_link_state as link_cases    # noqa: E402
from tests.installer_names import whole_installer     # noqa: E402

installer = whole_installer(link_cases.installer)

COMMANDS = ['install', 'nix-install', 'install-user-files']
AT_LOGIN = 'Toshy is set to start at login.'
IF_ENTRIES_RUN = 'Toshy is set to start at login, if your desktop runs autostart entries.'
SWITCHED_OFF = "Toshy does not start at login: 'Autostart Toshy' is switched off."
WILL_NOT = 'Toshy will not start at login'
START_THERE = "To start it, run 'toshy-config-restart' in a terminal of your desktop session."
START_LATER = "After the next login, 'toshy-config-restart' starts or restarts it."
OLD_RUNS = 'The old version of Toshy is still running.'
SWITCH_THERE = ("To start the new one, run 'toshy-config-restart' in a terminal of your desktop "
                'session. Otherwise that happens the next time Toshy starts.')
SWITCH_LATER = "After the next login, 'toshy-config-restart' starts or restarts the new one."
ALL_TEXTS = [AT_LOGIN, IF_ENTRIES_RUN, SWITCHED_OFF, WILL_NOT, START_THERE, START_LATER,
                OLD_RUNS, SWITCH_THERE, SWITCH_LATER]
ENTRY_NAME = 'Toshy_Config_Autostart.desktop'


@pytest.fixture
def scene(tmp_path, monkeypatch, capsys):
    return _Scene(tmp_path, monkeypatch, capsys)


class _Scene:
    def __init__(self, tmp_path, monkeypatch, capsys):
        self.home = tmp_path / 'home of a user'
        self.toshy_dir = self.home / '.config' / 'toshy'
        self.toshy_dir.mkdir(parents=True)
        self.autostart = self.home / '.config' / 'autostart'
        self.monkeypatch, self.capsys = monkeypatch, capsys
        monkeypatch.delenv('XDG_CONFIG_HOME', raising=False)    # it names another home's folder
        self.commands_found = {'pgrep'}
        self.proc_root = tmp_path / 'proc'
        env_context = sys.modules[installer.own_pids_with_program.__module__]
        monkeypatch.setattr(env_context, 'PROC_ROOT', str(self.proc_root))
        self.add_process(os.getpid(), 'python3', 'setup_toshy.py', 'install')
        self.stand_ins = {'original_environ_items': ()}     # no desktop session

    def add_process(self, pid, *cmdline, uid=os.getuid()):
        pid_dir = self.proc_root / str(pid)
        pid_dir.mkdir(parents=True)
        (pid_dir / 'status').write_text(f'State:\tS (sleeping)\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n')
        (pid_dir / 'comm').write_text(os.path.basename(cmdline[0])[:15] + '\n')
        (pid_dir / 'cmdline').write_text(''.join(arg + '\0' for arg in cmdline))

    def store_preference(self, value):
        db_path = self.toshy_dir / 'toshy_user_preferences.sqlite'
        with contextlib.closing(sqlite3.connect(db_path)) as cnxn:
            cnxn.execute('CREATE TABLE config_preferences (name TEXT, value TEXT)')
            cnxn.executemany('INSERT INTO config_preferences VALUES (?, ?)',
                                [('optspec_layout', 'US'), ('autostart_config_nonsystemd', value),
                                ('start_splash', 'True')])
            cnxn.commit()

    def startup_script(self, text='#!/bin/bash\nvolumeicon &\n', conf_text=''):
        """antiX's desktop-session folder"""
        folder = self.home / '.desktop-session'
        folder.mkdir()
        (folder / 'desktop-session.conf').write_text(conf_text)
        (folder / 'startup').write_text(text)
        return folder / 'startup'

    def closing(self, command_name='install', init_system='runit', reasons=(), marker=False,
                polo_relogin=False, gnome_relogin=False, gnome_later=False,
                group_warned=False):
        """The '>>' lines of the closing as one text, after the real login entry step"""
        which = shutil.which
        stand_ins = {
            'home_dir': str(self.home), 'autostart_dir_path': str(self.autostart),
            'systemd_services_in_use': lambda: False,
            'reboot_marker_present': lambda: marker, 'create_reboot_marker': lambda: None,
            'polo_helper_needs_relogin': lambda: polo_relogin,
            'gnome_extensions_reminder_due': lambda: False, 'start_tray_icon': lambda: False,
            'warn_if_missing_input_group': lambda: group_warned,
            'env_ctx': installer.env_ctx.replace(DISTRO_ID='antix', DESKTOP_ENV='icewm'),
            'skipped_tasks_lst': [], **self.stand_ins,
        }
        saved = {name: getattr(installer, name) for name in stand_ins}
        saved_cnfg = getattr(installer, 'cnfg', None)
        self.monkeypatch.setattr(shutil, 'which', lambda name, *args, **kwargs:
            f'/stand-in/{name}' if name in self.commands_found
            else None if name == 'pgrep' else which(name, *args, **kwargs))
        try:
            for name, value in stand_ins.items():
                setattr(installer, name, value)
            installer.cnfg = cnfg = installer.InstallerSettings()
            cnfg.toshy_dir_path = str(self.toshy_dir)
            cnfg.init_system = init_system
            cnfg.gnome_ext_relogin_needed = gnome_relogin
            if gnome_later:
                cnfg.reboot_reasons.append('gnome_ext_later')
            installer.autostart_config_nonsystemd()
            self.autostart_off = installer.autostart_is_switched_off()
            for reason_word in reasons:
                installer.add_reboot_reason(reason_word)
            self.capsys.readouterr()
            if command_name == 'install-user-files':
                self._close_user_files(cnfg)
            else:
                cnfg.nix_install = command_name == 'nix-install'
                installer.finish_install_with_reboot_check()
        finally:
            for name, value in saved.items():
                setattr(installer, name, value)
            installer.cnfg = saved_cnfg
        output = self.capsys.readouterr().out
        lines = [line.partition('  >>  ')[2] for line in output.splitlines() if '  >>  ' in line]
        assert all(len(line) <= 72 or ' ' not in line for line in lines), lines
        return re.sub(r'\s+', ' ', ' '.join(lines))

    def _close_user_files(self, cnfg):
        """run_user_files_sequence() with every step before its closing stood in for"""
        def stand_in_shutdown(exit_code):
            raise SystemExit(exit_code)
        runtime_dir = self.home / 'runtime'
        link_cases._make_python(str(runtime_dir))
        self.monkeypatch.setenv('TOSHY_RUNTIME_DIR', str(runtime_dir))
        steps = {name: (lambda *args, **kwargs: None) for name in (
            'get_environment_info', 'check_runtime_revision', 'dot_Xmodmap_warning',
            'ask_user_files_questions', 'install_user_files_steps')}
        steps['safe_shutdown'] = stand_in_shutdown
        saved = {name: getattr(installer, name) for name in steps}
        try:
            for name, value in steps.items():
                setattr(installer, name, value)
            with pytest.raises(SystemExit) as shutdown:
                installer.run_user_files_sequence(cnfg)
            assert shutdown.value.code == 0
        finally:
            for name, value in saved.items():
                setattr(installer, name, value)


def _assert_says(closing_text, *expected):
    found = [text for text in ALL_TEXTS if text in closing_text]
    assert found == [text for text in ALL_TEXTS if text in expected], closing_text


@pytest.mark.parametrize('command_name', COMMANDS)
@pytest.mark.parametrize('preference, login_text', [(None, IF_ENTRIES_RUN), ('True', IF_ENTRIES_RUN),
                                                    ('False', SWITCHED_OFF)])
def test_login_start_follows_the_preference(scene, command_name, preference, login_text):
    if preference is not None:
        scene.store_preference(preference)
    _assert_says(scene.closing(command_name), login_text, START_THERE)
    assert os.path.lexists(scene.autostart / ENTRY_NAME) == (login_text == IF_ENTRIES_RUN)
    assert scene.autostart_off == (login_text == SWITCHED_OFF)


@pytest.mark.parametrize('command_name', COMMANDS)
@pytest.mark.parametrize('init_system', ['systemd', None, ''])
def test_nothing_with_systemd_or_an_unknown_init_system(scene, command_name, init_system):
    _assert_says(scene.closing(command_name, init_system=init_system))


@pytest.mark.parametrize('due', [
    dict(reasons=['group']), dict(reasons=['path', 'udev', 'path']), dict(marker=True),
    dict(polo_relogin=True), dict(gnome_relogin=True), dict(command_name='install-user-files', group_warned=True)])
def test_the_next_login_must_come_first(scene, due):
    _assert_says(scene.closing(**due), IF_ENTRIES_RUN, START_LATER)


@pytest.mark.parametrize('command_name', COMMANDS)
def test_gnome_starts_its_extension_at_login(scene, command_name):
    wanted = "GNOME starts Toshy's window extension at login. Log out and back in"
    for init_system in ('systemd', 'runit'):
        assert wanted in scene.closing(command_name, init_system=init_system, gnome_relogin=True)
        assert wanted not in scene.closing(command_name, init_system=init_system)


@pytest.mark.parametrize('command_name', COMMANDS)
@pytest.mark.parametrize('init_system', ['systemd', 'runit'])
def test_another_extension_until_that_login(scene, command_name, init_system):
    text = scene.closing(command_name, init_system=init_system, gnome_later=True)
    assert "NOTE: GNOME starts Toshy's own window extension at the next login. Until then" in text
    assert 'ALERT' not in text and 'MUST' not in text
    if init_system == 'runit':          # Toshy does not wait for that login
        _assert_says(text, IF_ENTRIES_RUN, START_THERE)


def test_other_reasons_do_not_wait_for_the_next_login(scene):
    _assert_says(scene.closing(reasons=['path', 'cinnamon']), IF_ENTRIES_RUN, START_THERE)


def _add_keymapper(scene, pid, **options):
    venv_bin = f'{scene.toshy_dir}/.venv/bin'
    scene.add_process(pid, f'{venv_bin}/python', f'{venv_bin}/xwaykeyz', '-w', '-c',
                        f'{scene.toshy_dir}/toshy_config.py', **options)


@pytest.mark.parametrize('command_name', COMMANDS)
@pytest.mark.parametrize('preference, login_text', [('True', IF_ENTRIES_RUN), ('False', SWITCHED_OFF)])
def test_old_keymapper_still_runs(scene, command_name, preference, login_text):
    scene.store_preference(preference)
    _add_keymapper(scene, 9004242)
    _assert_says(scene.closing(command_name), login_text, OLD_RUNS, SWITCH_THERE)


@pytest.mark.parametrize('due', [
    dict(reasons=['group']), dict(polo_relogin=True),
    dict(command_name='install-user-files', group_warned=True)])
def test_old_keymapper_when_the_next_login_must_come_first(scene, due):
    _add_keymapper(scene, 9004242)
    _assert_says(scene.closing(**due), IF_ENTRIES_RUN, OLD_RUNS, SWITCH_LATER)


def test_old_keymapper_with_systemd(scene):
    _add_keymapper(scene, 9004242)
    _assert_says(scene.closing(init_system='systemd'))


def test_other_processes_are_not_the_old_keymapper(scene):
    _add_keymapper(scene, 9004242, uid=os.getuid() + 1)
    scene.add_process(9004243, 'vim', '/home/someone/src/xwaykeyz/README.md')
    scene.add_process(9004250, 'tail', '-f', '/var/log/xwaykeyz')
    _assert_says(scene.closing(), IF_ENTRIES_RUN, START_THERE)


def test_startup_script_of_antix(scene):
    startup_path = scene.startup_script()
    _assert_says(scene.closing(), AT_LOGIN, START_THERE)
    assert 'toshy-idempotent-autostart' in startup_path.read_text()


@pytest.mark.parametrize('conf_text, ignored', [
    ('LOAD_STARTUP_FILE="false"\n', True),
    ('LOAD_STARTUP_FILE="false"\nLOAD_XDG_AUTOSTART="true"\n', False),
    ('LOAD_XDG_AUTOSTART="false"\nLOAD_STARTUP_FILE="true"\n', False)])
def test_startup_script_that_desktop_session_does_not_run(scene, conf_text, ignored):
    scene.startup_script(conf_text=conf_text)
    closing_text = scene.closing()
    _assert_says(closing_text, WILL_NOT if ignored else AT_LOGIN, START_THERE)
    assert ('LOAD_STARTUP_FILE' in closing_text) == ignored


def test_startup_script_that_toshy_leaves_alone(scene):
    """The step warns about it; Toshy may start all the same, so the closing concludes nothing"""
    startup_path = scene.startup_script()
    startup_path.rename(scene.home / 'dotfiles-startup')
    startup_path.symlink_to(scene.home / 'dotfiles-startup')
    _assert_says(scene.closing(), IF_ENTRIES_RUN, START_THERE)


@pytest.mark.parametrize('preference, login_text', [('True', WILL_NOT), ('False', SWITCHED_OFF)])
def test_entry_that_cannot_be_changed(scene, preference, login_text):
    scene.store_preference(preference)
    # 'ln -sf' and 'rm -f' both fail on a folder that is not empty at the entry's place
    (scene.autostart / ENTRY_NAME / ENTRY_NAME).mkdir(parents=True)
    (scene.autostart / ENTRY_NAME / ENTRY_NAME / 'kept').write_text('')
    closing_text = scene.closing()
    _assert_says(closing_text, login_text, START_THERE)
    assert ('could not be made' in closing_text) == (login_text == WILL_NOT)


@pytest.mark.parametrize('preference, login_text', [('True', WILL_NOT), ('False', SWITCHED_OFF)])
def test_pgrep_missing(scene, preference, login_text):
    scene.commands_found.clear()
    scene.store_preference(preference)
    closing_text = scene.closing()
    _assert_says(closing_text, login_text, START_THERE)
    assert ("'pgrep' command" in closing_text) == (login_text == WILL_NOT)


# End of file #
