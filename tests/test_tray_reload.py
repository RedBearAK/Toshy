#!/usr/bin/env python3
"""
tests/test_tray_reload.py

When the installer starts the tray icon. During an update, one that is running is replaced as
soon as the files, the Python packages, the terminal commands, the desktop entries and the icons
are in place, and the end of the install does not start it again, with a reboot due or not. When
none is running it is started at the end, and not with a reboot due. With the preference against
loading it, a running one is left alone.

The command sequences run whole, with their other steps replaced by recorders. A fake
'subprocess' answers 'pgrep' from a list of command lines and records the tray's starts.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261226'

import io
import os
import re
import sys
import shutil
import sqlite3
import tempfile
import contextlib
import subprocess
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import TESTS_DIR     # noqa: E402
sys.path.insert(0, TESTS_DIR)
import test_runtime_link_state as link_cases     # noqa: E402
from tests.installer_names import whole_installer     # noqa: E402

installer = whole_installer(link_cases.installer)

RELOAD_LINE     = 'Restarting the tray icon that is running'
USER_FILES_LINE = 'Tray icon has been (re)started with the updated files.'
NEXT_LOGIN_LINE = 'Tray icon will appear at the next login.'
BANNER_MARK     = 'REBOOT BANNER STAND-IN'
COMMANDS        = ('install', 'nix-install', 'install-user-files')

# What must be done before the tray is replaced, and what need not be, by command
STEPS_BEFORE = {
    'install':              ['install_toshy_files', 'install_pip_packages', 'install_bin_commands',
                             'install_desktop_apps'],
    'nix-install':          ['install_toshy_files', 'install_bin_commands', 'install_desktop_apps'],
    'install-user-files':   ['install_toshy_files', 'install_bin_commands', 'install_desktop_apps'],
}
STEPS_AFTER = ['setup_kwin_dbus_script', 'cleanup_legacy_kwin_dbus_autostart',
               'apply_cutefish_tweaks', 'setup_systemd_services', 'apply_desktop_tweaks']
# Every other step of the sequences, which must not run here
OTHER_STEPS = [
    'get_environment_info', 'ask_admin_capability', 'dot_Xmodmap_warning', 'ask_is_distro_updated',
    'refuse_missing_fedora_pkg_mgr', 'gnome_extensions_step', 'cosmic_compose_key_step',
    'check_kde_app_switcher', 'check_polo_window_info', 'elevate_privileges', 'install_distro_pkgs',
    'setup_uinput_module', 'install_libinput_dwt_quirk', 'install_udev_rules', 'verify_user_groups',
    'preflight_keymapper_source', 'backup_toshy_config', 'autostart_systemd_kickstarter',
    'autostart_config_nonsystemd', 'prep_keymapper_files', 'setup_python_vir_env',
    'polo_helper_step', 'check_runtime_revision', 'ask_barebones_question_early',
    'install_steamos_keep_list', 'show_rc_files_reminder', 'show_linked_cfg_file_reminder',
    'show_touchpad_quirk_notice', 'create_reboot_marker', 'remove_reboot_marker',
]


class _FakeSubprocess:
    """'processes' are the command lines of this user's processes; 'pgrep_missing' and
    'tray_missing' make the start of that program fail."""
    SubprocessError     = subprocess.SubprocessError
    CalledProcessError  = subprocess.CalledProcessError

    def __init__(self, steps, processes=(), pgrep_missing=False, tray_missing=False):
        self.steps = steps
        self.processes = processes
        self.pgrep_missing = pgrep_missing
        self.tray_missing = tray_missing
        self.start_options = []

    def run(self, cmd_lst, **kwargs):
        if cmd_lst[0] == 'pgrep':
            if self.pgrep_missing:
                raise FileNotFoundError(2, 'No such file or directory', 'pgrep')
            assert cmd_lst[1:4] == ['-u', str(os.getuid()), '-f'], cmd_lst
            found = any(re.search(cmd_lst[4], line) for line in self.processes)
            return types.SimpleNamespace(returncode=0 if found else 1)
        assert cmd_lst[0] == 'ln', cmd_lst
        self.steps.append('autostart entry')
        return types.SimpleNamespace(returncode=0)

    def Popen(self, cmd_lst, **kwargs):
        assert cmd_lst == [os.path.join(installer.home_dir, '.local', 'bin', 'toshy-tray')], cmd_lst
        if self.tray_missing:
            raise FileNotFoundError(2, 'No such file or directory', cmd_lst[0])
        self.steps.append('tray start')
        self.start_options.append(kwargs)
        return types.SimpleNamespace(pid=4242)


def _tray_lines(home, layout='app'):
    """Command lines of a running tray icon, between those of other programs"""
    folder = f'{home}/.config/toshy' + ('/app' if layout == 'app' else '')
    return ['/usr/lib/systemd/systemd --user', f'{home}/.config/toshy/.venv/bin/python {folder}/toshy_tray.py',
            '/usr/bin/plasmashell --no-respawn']


def _look_alikes(home):
    """Other programs with the tray's file or name on their command line"""
    script = f'{home}/.config/toshy/app/toshy_tray.py'
    return [f'vim {script}', f'/usr/bin/python3 -m pdb {script}', f'/usr/bin/python3 {script}.orig',
            f'tail -f {home}/toshy-tray.log', f'/usr/bin/python3 /home/another/.config/toshy/app/toshy_tray.py',
            f'bash {home}/.local/bin/toshy-tray', f'/usr/bin/kate {script} {script}']


def _run(command_name, processes_fn=lambda home: [], preference=None, reboot_due=False, **fake_options):
    """Run a whole command sequence. Returns (steps in order, output, tray start options)"""
    scratch = tempfile.mkdtemp(prefix='toshy-tray-reload-')
    home = os.path.join(scratch, 'home')
    toshy_dir = os.path.join(home, '.config', 'toshy')
    os.makedirs(toshy_dir)
    if preference is not None:
        with contextlib.closing(sqlite3.connect(os.path.join(toshy_dir, 'toshy_user_preferences.sqlite'))) as cnxn:
            cnxn.execute('CREATE TABLE config_preferences (name TEXT, value TEXT)')
            cnxn.executemany('INSERT INTO config_preferences VALUES (?, ?)',
                                [('optspec_layout', 'US'), ('autoload_tray_icon', str(preference)),
                                 ('forced_numpad', 'True')])
            cnxn.commit()
    runtime_dir = os.path.join(scratch, 'runtime')
    link_cases._make_python(runtime_dir)
    steps = []
    fake = _FakeSubprocess(steps, processes_fn(home), **fake_options)

    def recorder(step_name):
        return lambda *args, **kwargs: steps.append(step_name)

    def stand_in_shutdown(exit_code):
        raise SystemExit(exit_code)
    link_state = 'absent' if command_name == 'install' else 'folder'
    stand_ins = {name: (lambda *args, **kwargs: None) for name in OTHER_STEPS}
    stand_ins.update({name: recorder(name) for name in {*STEPS_BEFORE['install'], *STEPS_AFTER}})
    stand_ins.update({
        'subprocess': fake, 'home_dir': home, 'safe_shutdown': stand_in_shutdown,
        'autostart_dir_path': os.path.join(home, '.config', 'autostart'),
        'error': lambda *args, **kwargs: print('(EE)', *args),
        'runtime_link_state': lambda: (runtime_dir, link_state),
        'get_supported_distro_ids_lst': lambda: [installer.env_ctx.DISTRO_ID],
        'reboot_marker_present': lambda: reboot_due,
        'warn_if_missing_input_group': lambda: reboot_due,
        'systemd_services_in_use': lambda: False,
        'polo_helper_needs_relogin': lambda: False,
        'gnome_extensions_reminder_due': lambda: False,
        'show_reboot_prompt': lambda: print(BANNER_MARK),
        'env_ctx': installer.env_ctx.replace(DISTRO_ID='fedora', DESKTOP_ENV='kde', DE_MAJ_VER='6'),
        'skipped_tasks_lst': [],
    })
    if not hasattr(installer, 'cnfg'):
        installer.cnfg = installer.InstallerSettings()
    saved = {name: getattr(installer, name) for name in [*stand_ins, 'cnfg']}
    saved_environ = dict(os.environ)
    output = io.StringIO()
    try:
        for name, value in stand_ins.items():
            setattr(installer, name, value)
        installer.cnfg = cnfg = installer.InstallerSettings()
        cnfg.toshy_dir_path = toshy_dir
        cnfg.prep_only = False
        cnfg.skip_update_check = True
        os.environ['HOME'] = home
        os.environ.pop('XDG_CONFIG_HOME', None)     # it names another home's folder
        os.environ['TOSHY_RUNTIME_DIR'] = runtime_dir
        sequence_fn = {'install': installer.run_install_sequence, 'nix-install': installer.run_nix_install_sequence,
                        'install-user-files': installer.run_user_files_sequence}[command_name]
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            try:
                sequence_fn(cnfg)
                exit_code = None
            except SystemExit as exit_err:
                exit_code = exit_err.code
        assert exit_code == 0, (command_name, exit_code, output.getvalue())
    finally:
        os.environ.clear()
        os.environ.update(saved_environ)
        for name, value in saved.items():
            setattr(installer, name, value)
        shutil.rmtree(scratch)
    return steps, output.getvalue(), fake.start_options


def _assert_steps(command_name, steps, early, label):
    """The steps in their order, the tray's start in the early place, at the end, or (None) nowhere"""
    without_entry = [step for step in steps if step != 'autostart entry']
    expected = STEPS_BEFORE[command_name] + (['tray start'] if early else []) + STEPS_AFTER
    expected += ['tray start'] if early is False else []
    assert without_entry == expected, (label, steps)


def test_running_tray_is_replaced_early_and_once():
    for command_name in COMMANDS:
        for reboot_due in (False, True):
            for layout in ('app', 'before the app folder'):
                label = (command_name, reboot_due, layout)
                steps, output, options = _run(
                    command_name, lambda home: _tray_lines(home, layout), reboot_due=reboot_due,
                    preference=(True if layout == 'app' else None))
                _assert_steps(command_name, steps, True, label)
                assert steps.index('autostart entry') < steps.index('tray start'), (label, steps)
                assert output.count(RELOAD_LINE) == 1, (label, output)
                # Not ended by Ctrl+C in the installer, which goes on for a while
                assert options[0].get('start_new_session') is True, (label, options)
                if command_name == 'install-user-files':
                    assert USER_FILES_LINE in output and NEXT_LOGIN_LINE not in output, (label, output)
                else:
                    assert (BANNER_MARK in output) == reboot_due, (label, output)
    return True


def test_without_a_running_tray_it_starts_at_the_end():
    for command_name in COMMANDS:
        for processes_fn in (lambda home: [], _look_alikes):
            for reboot_due in (True, False):
                label = (command_name, processes_fn.__name__, reboot_due)
                steps, output, _options = _run(command_name, processes_fn, reboot_due=reboot_due)
                _assert_steps(command_name, steps, None if reboot_due else False, label)
                assert RELOAD_LINE not in output, (label, output)
                if command_name == 'install-user-files':
                    assert (USER_FILES_LINE in output) != reboot_due, (label, output)
                    assert (NEXT_LOGIN_LINE in output) == reboot_due, (label, output)
    return True


def test_preference_against_the_tray_leaves_a_running_one_alone():
    for command_name in COMMANDS:
        for reboot_due in (False, True):
            label = (command_name, reboot_due)
            steps, output, _options = _run(command_name, _tray_lines, preference=False, reboot_due=reboot_due)
            _assert_steps(command_name, steps, None, label)
            assert 'autostart entry' not in steps, (label, steps)
            for line in (RELOAD_LINE, USER_FILES_LINE, NEXT_LOGIN_LINE):
                assert line not in output, (label, output)
    return True


def test_problems_do_not_stop_the_install():
    for command_name in COMMANDS:
        # Not known whether one is running: the start at the end replaces it
        steps, output, _options = _run(command_name, _tray_lines, pgrep_missing=True)
        _assert_steps(command_name, steps, False, command_name)
        assert RELOAD_LINE not in output, output
        # The launcher cannot be started
        steps, output, _options = _run(command_name, _tray_lines, tray_missing=True)
        _assert_steps(command_name, steps, None, command_name)
        assert 'Problem while starting the tray icon' in output, output
        for line in (RELOAD_LINE, USER_FILES_LINE):
            assert line not in output, output
    return True


def main():
    test_fns = [
        test_running_tray_is_replaced_early_and_once,
        test_without_a_running_tray_it_starts_at_the_end,
        test_preference_against_the_tray_leaves_a_running_one_alone,
        test_problems_do_not_stop_the_install,
    ]
    passed_cnt = 0
    for test_fn in test_fns:
        try:
            passed_cnt += bool(test_fn())
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err}')
    print(f'\nScore: {passed_cnt}/{len(test_fns)} test groups passed')
    return 0 if passed_cnt == len(test_fns) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
