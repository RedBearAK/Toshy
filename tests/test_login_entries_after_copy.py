#!/usr/bin/env python3
"""
tests/test_login_entries_after_copy.py

An update of Toshy in a scratch home, with the installer's own backup, copy and login entry
steps; every other step of the sequence is a stand-in.

- Both install sequences make the two login entries that lead into Toshy's folder before the
  step that follows the copy: an old entry leading to a folder the new version no longer has
  is right again when that step starts. The preference that turns the config entry off counts.
- An autostart folder that cannot be used does not stop the sequence there, nor at the tray's
  entry.
- What lies beside 'app' in the checkout (a leftover '.venv' or 'result', a link that leads nowhere)
  is not copied and does not stop the copy. A link to a file inside 'app' is copied as that file.
- When Toshy's files cannot be removed or copied, the installer says what failed, names the
  backup, gives the command that puts it back, and ends with status 1. After that command a
  second run carries the user's customizations over.
- After two failed runs the backup named is the one that holds the config file, not the empty one
  of the second run. A later run that works says where that config file is.

Runnable standalone (accumulates a score in main) and collectable by pytest.
"""
__version__ = '20261226'

import io
import os
import re
import sys
import errno
import shutil
import sqlite3
import builtins
import tempfile
import contextlib
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import make_shipped_dir, program_dir, shipped_dir_in     # noqa: E402
sys.dont_write_bytecode = True

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
import setup_toshy                                          # noqa: E402
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix

from tests.installer_names import whole_installer           # noqa: E402

installer = whole_installer(setup_toshy)

KICKSTART_ENTRY = 'Toshy_Systemd_Service_Kickstart.desktop'
CONFIG_ENTRY = 'Toshy_Config_Autostart.desktop'
DB_NAME = 'toshy_user_preferences.sqlite'
SLICE_TEXT = ("###  SLICE_MARK_START: {name}  ###\n{body}\n###  SLICE_MARK_END: {name}  ###\n")
_MISSING = object()


class _NextStep(Exception):
    """Ends a sequence at the step after the login entries."""


def _next_step(*args, **kwargs):
    raise _NextStep()


def _nothing(*args, **kwargs):
    return None


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as file:
        file.write(text)


class _Update:
    """A home with an install whose desktop entries are in a folder named 'desktop', and a
    small checkout to install, which keeps them where the repository has them."""

    def __init__(self, config_entry_wanted=None, old_install=True):
        self.root = tempfile.mkdtemp(prefix='toshy-login-entries-')
        self.home = os.path.join(self.root, 'home of a user')
        self.toshy_dir = os.path.join(self.home, '.config', 'toshy')
        self.autostart = os.path.join(self.home, '.config', 'autostart')
        self.checkout = os.path.join(self.root, 'checkout')
        self.output = io.StringIO()
        self.saved = {}
        os.makedirs(self.autostart)
        shipped = make_shipped_dir(self.checkout)
        for entry in (KICKSTART_ENTRY, CONFIG_ENTRY):
            _write(os.path.join(shipped, 'desktop-files', entry), '[Desktop Entry]\n')
        for cfg_name in ('toshy_config.py', 'toshy_config_barebones.py'):
            _write(os.path.join(shipped, 'default-toshy-config', cfg_name),
                    '# new default\n' + SLICE_TEXT.format(name='user_apps', body='pass'))
        _write(os.path.join(shipped, 'toshy_tray.py'), '# tray\n')
        if old_install:
            _write(os.path.join(self.toshy_dir, 'toshy_config.py'),
                    '# old\n' + SLICE_TEXT.format(name='user_apps', body="my_terms = ['foot', 'kitty', 'st']"))
            for entry in (KICKSTART_ENTRY, CONFIG_ENTRY):
                old_path = os.path.join(self.toshy_dir, 'desktop', entry)
                _write(old_path, '[Desktop Entry]\n')
                os.symlink(old_path, os.path.join(self.autostart, entry))
        if config_entry_wanted is not None:
            with contextlib.closing(sqlite3.connect(os.path.join(self.toshy_dir, DB_NAME))) as cnxn:
                cnxn.execute('CREATE TABLE config_preferences (name TEXT, value TEXT)')
                cnxn.executemany('INSERT INTO config_preferences VALUES (?, ?)',
                                    [('optspec_layout', 'US'), ('forced_numpad', 'True'),
                                    ('autostart_config_nonsystemd', str(config_entry_wanted))])
                cnxn.commit()

    def __enter__(self):
        stand_ins = {
            'home_dir': self.home, 'autostart_dir_path': self.autostart, 'this_file_dir': self.checkout,
            '_installer_tmp_dir': os.path.join(self.root, 'installer-tmp'),
            'error': lambda *args, **kwargs: print('(EE)', *args),
            'warn': lambda *args, **kwargs: print('(WW)', *args),
            # Before the copy, in run_install_sequence()
            'runtime_link_state': lambda: ('/nonexistent/toshy-runtime', 'absent'),
            'get_environment_info': _nothing, 'ask_admin_capability': _nothing,
            'dot_Xmodmap_warning': _nothing, 'refuse_missing_fedora_pkg_mgr': _nothing,
            'get_supported_distro_ids_lst': lambda: [installer.env_ctx.DISTRO_ID],
            'gnome_extensions_step': _nothing, 'cosmic_compose_key_step': _nothing,
            'check_kde_app_switcher': _nothing, 'check_polo_window_info': _nothing,
            'preflight_keymapper_source': _nothing,
            # The step after the login entries, in each sequence
            'prep_keymapper_files': _next_step, 'install_bin_commands': _next_step,
        }
        os.mkdir(stand_ins['_installer_tmp_dir'], 0o700)
        for name, value in stand_ins.items():
            self.saved[name] = getattr(installer, name)
            setattr(installer, name, value)
        self.saved['env_ctx'] = installer.env_ctx
        installer.env_ctx = installer.env_ctx.replace(DISTRO_ID='fedora', DESKTOP_ENV='xfce')
        self.saved_cnfg = getattr(installer, 'cnfg', _MISSING)
        self.new_run()
        return self

    def new_run(self):
        installer.cnfg = cnfg = installer.InstallerSettings()
        cnfg.toshy_dir_path = self.toshy_dir
        cnfg.db_file_path = os.path.join(self.toshy_dir, cnfg.db_file_name)
        cnfg.prep_only = False
        cnfg.unprivileged_user = cnfg.skip_update_check = True      # no 'sudo', no question

    def run(self, sequence_name):
        """'next step', or the status the installer ended with"""
        sequences = {'install': lambda: installer.run_install_sequence(installer.cnfg),
                        'user files': installer.install_user_files_steps}
        with contextlib.redirect_stdout(self.output), contextlib.redirect_stderr(self.output):
            try:
                sequences[sequence_name]()
            except _NextStep:
                return 'next step'
            except SystemExit as exit_err:
                return exit_err.code
        return 'whole sequence'

    def entries(self):
        """Each login entry: where it leads, or 'dangling'"""
        found = {}
        for name in sorted(os.listdir(self.autostart)):
            path = os.path.join(self.autostart, name)
            found[name] = os.path.realpath(path) if os.path.exists(path) else 'dangling'
        return found

    def __exit__(self, *exc_info):
        for name, value in self.saved.items():
            setattr(installer, name, value)
        if self.saved_cnfg is _MISSING:
            del installer.cnfg
        else:
            installer.cnfg = self.saved_cnfg
        shutil.rmtree(self.root)
        return False


def test_entries_lead_into_the_new_files_before_the_next_step():
    for sequence_name in ('install', 'user files'):
        for wanted in (None, True, False):
            with _Update(config_entry_wanted=wanted) as update:
                label = (sequence_name, wanted)
                assert update.run(sequence_name) == 'next step', (label, update.output.getvalue())
                assert not os.path.exists(os.path.join(update.toshy_dir, 'desktop')), label
                folder = os.path.join(os.path.realpath(installer.program_folder(update.toshy_dir)), 'desktop-files')
                expected = {KICKSTART_ENTRY: os.path.join(folder, KICKSTART_ENTRY)}
                if wanted is not False:
                    expected[CONFIG_ENTRY] = os.path.join(folder, CONFIG_ENTRY)
                assert update.entries() == expected, (label, update.entries())
    return True


def test_unusable_autostart_folder_does_not_stop_the_install():
    for sequence_name in ('install', 'user files'):
        with _Update(old_install=False) as update:
            os.rmdir(update.autostart)
            _write(update.autostart, 'a file in the way\n')
            assert update.run(sequence_name) == 'next step', update.output.getvalue()
            printed = update.output.getvalue()
            assert f"make sure '{update.autostart}' exists" in printed, printed
            assert 'systemd kickstarter' in printed and 'setting up config autostart' in printed, printed
    return True


def test_unusable_autostart_folder_does_not_stop_the_tray_step():
    with _Update(old_install=False) as update:
        os.rmdir(update.autostart)
        _write(update.autostart, 'a file in the way\n')
        with contextlib.redirect_stdout(update.output):
            installer.autostart_tray_icon()
        assert 'setting up tray icon autostart' in update.output.getvalue(), update.output.getvalue()
        assert installer.cnfg.autostart_tray_icon is True       # still started at the end
    return True


def test_strays_in_the_checkout_do_not_matter():
    with _Update() as update:
        shipped = shipped_dir_in(update.checkout)
        os.symlink('/nonexistent/editor-lock', os.path.join(update.checkout, '.#setup_toshy.py'))
        os.symlink('user@nowhere.1234', os.path.join(shipped, '.#toshy_tray.py'))
        os.symlink('toshy_tray.py', os.path.join(shipped, 'tray-by-another-name.py'))
        _write(os.path.join(update.checkout, '.venv', 'pyvenv.cfg'), 'home = /usr/bin\n')
        _write(os.path.join(update.checkout, 'result', 'share', 'store.txt'), 'from nix\n')
        assert update.run('install') == 'next step', update.output.getvalue()
        assert '(EE)' not in update.output.getvalue(), update.output.getvalue()
        installed = [name for _folder, folders, files in os.walk(update.toshy_dir) for name in folders + files]
        assert not {'.#setup_toshy.py', '.#toshy_tray.py', '.venv', 'result', 'store.txt'} & set(installed), installed
        assert {'toshy_tray.py', KICKSTART_ENTRY} <= set(installed), installed
        with open(os.path.join(program_dir(update.toshy_dir), 'tray-by-another-name.py'), encoding='utf-8') as file:
            assert file.read() == '# tray\n'
    return True


def _disk_full_after_some_files(source, dest, **kwargs):
    """copytree() on a disk that fills up: it makes the folder and lists what failed"""
    os.makedirs(dest)
    full = f'[Errno {errno.ENOSPC}] No space left on device'
    raise shutil.Error([(os.path.join(source, name), os.path.join(dest, name), f"{full}: '{name}'")
                        for name in ('toshy_tray.py', 'assets/icon.svg', 'scripts/toshy_versions.py')])


def _one_file_cannot_be_removed(path, *args, **kwargs):
    os.unlink(os.path.join(path, 'toshy_config.py'))
    raise PermissionError(errno.EACCES, 'Permission denied', os.path.join(path, 'desktop'))


def _copy_makes_nothing(source, dest, **kwargs):
    raise PermissionError(errno.EACCES, 'Permission denied', dest)


def _no_config_in_the_checkout(source, dest, **kwargs):
    os.makedirs(os.path.join(dest, 'scripts'))
    _write(os.path.join(dest, 'config-folder-README'), 'what is yours\n')


def _with_shutil(name, stand_in, action):
    """Run 'action' with a stand-in for shutil.copytree() or shutil.rmtree() where it works on
    Toshy's folder: the copy fills the program folder, and the removal takes the config folder.
    The backup's copy and the test's own cleanup keep the real one"""
    saved = getattr(shutil, name)

    def for_the_toshy_folder(*args, **kwargs):
        toshy_dir = installer.cnfg.toshy_dir_path
        is_toshy_folder = args[1] == program_dir(toshy_dir) if name == 'copytree' else args[0] == toshy_dir
        return (stand_in if is_toshy_folder else saved)(*args, **kwargs)

    setattr(shutil, name, for_the_toshy_folder)
    try:
        return action()
    finally:
        setattr(shutil, name, saved)


def test_failed_copy_stops_and_names_the_backup():
    cases = {
        'disk full':        ('copytree', _disk_full_after_some_files, 'Failed to copy the Toshy files',
                                ['No space left on device', 'the first of 3 problems']),
        'not removable':    ('rmtree', _one_file_cannot_be_removed,
                                'Failed to remove the existing Toshy config folder', ['Permission denied']),
        'nothing made':     ('copytree', _copy_makes_nothing, 'Failed to copy the Toshy files', ['Permission denied']),
        'config missing':   ('copytree', _no_config_in_the_checkout, 'Failed to copy the Toshy files',
                                ['No such file or directory', 'toshy_config.py']),
    }
    for label, (function_name, stand_in, heading, reasons) in cases.items():
        with _Update(config_entry_wanted=False) as update:
            status = _with_shutil(function_name, stand_in, lambda: update.run('install'))
            printed = update.output.getvalue()
            assert status == 1, (label, status, printed)
            assert heading in printed and all(reason in printed for reason in reasons), (label, printed)
            assert 'Toshy files installed' not in printed and 'Failed to create backup' not in printed, printed
            backups_dir = os.path.join(update.home, '.config', 'toshy_config_backups')
            backup_dir = os.path.join(backups_dir, os.listdir(backups_dir)[0])
            assert f"Your config file and preferences are in the backup folder: '{backup_dir}'" in printed, (label, printed)

            # The printed command, then a second run: the customizations and preferences are back
            command = re.search(r'^    (mkdir -p .*)$', printed, re.MULTILINE).group(1)
            subprocess.run(['sh', '-c', command], check=True, timeout=30)
            shutil.rmtree(backup_dir)       # the next backup may get the same name, by the second
            update.new_run()
            assert update.run('install') == 'next step', (label, update.output.getvalue())
            with open(os.path.join(update.toshy_dir, 'toshy_config.py'), encoding='utf-8') as file:
                config_text = file.read()
            assert '# new default' in config_text and "my_terms = ['foot', 'kitty', 'st']" in config_text, label
            assert sorted(update.entries()) == [KICKSTART_ENTRY], (label, update.entries())
    return True


def _run_once_more(update, copy_works):
    """Another run of the installer: (its status, what it printed). Its own backup is removed
    after it, as the next run may come within the same second and use the same name."""
    update.new_run()
    start = len(update.output.getvalue())
    if copy_works:
        status = update.run('install')
    else:
        status = _with_shutil('copytree', _disk_full_after_some_files, lambda: update.run('install'))
    shutil.rmtree(installer.cnfg.config_backup_dir_path)
    return status, update.output.getvalue()[start:]


def test_runs_after_a_failed_one_name_the_backup_with_the_config():
    with _Update(old_install=False) as update:
        # What failed runs left: the folder is there, without the user's files
        os.makedirs(update.toshy_dir)
        backups_dir = os.path.join(update.home, '.config', 'toshy_config_backups')
        for name, file_names in (('toshy_20210203_040506', ('toshy_config.py',)),
                                    ('toshy_20220304_050607', ('toshy_config.py', DB_NAME)),
                                    ('toshy_20230405_060708', (DB_NAME,)),
                                    ('toshy_20230405_070809', ()),
                                    ('toshy_with_my_notes', ('toshy_config.py',))):
            os.makedirs(os.path.join(backups_dir, name))
            for file_name in file_names:
                _write(os.path.join(backups_dir, name, file_name), f'# from {name}\n')
        with_config = os.path.join(backups_dir, 'toshy_20220304_050607')

        status, printed = _run_once_more(update, copy_works=False)
        assert status == 1, printed
        assert f"Your config file and preferences are in the backup folder: '{with_config}'" in printed, printed
        assert f"cp -a '{with_config}/.' '{update.toshy_dir}'" in printed, printed

        # A run that works, with nothing put back: it says where the customizations are
        status, printed = _run_once_more(update, copy_works=True)
        assert status == 'next step' and f"The newest backup with one is '{with_config}'." in printed, printed
        command = re.search(r'^\t(cp -- .*toshy_config.py.*)$', printed, re.MULTILINE).group(1)
        subprocess.run(['sh', '-c', command], check=True, timeout=30)
        with open(os.path.join(update.toshy_dir, 'toshy_config.py'), encoding='utf-8') as file:
            assert file.read() == '# from toshy_20220304_050607\n'

        # The config file is there now
        status, printed = _run_once_more(update, copy_works=True)
        assert status == 'next step' and 'The newest backup with one' not in printed, printed

        # Nor when this run backed one up that it could not read, which the backup step reports
        update.new_run()
        installer.cnfg.config_backup_dir_path = os.path.realpath(with_config)
        shown = io.StringIO()
        with contextlib.redirect_stdout(shown):
            installer.show_config_left_in_backup()
        assert shown.getvalue() == '', shown.getvalue()

        # Without preferences beside it, and without any
        os.unlink(os.path.join(with_config, DB_NAME))
        shutil.rmtree(update.toshy_dir)
        os.makedirs(update.toshy_dir)
        status, printed = _run_once_more(update, copy_works=False)
        assert status == 1 and f"Your config file is in the backup folder: '{with_config}'" in printed, printed
        for name in ('toshy_20210203_040506', 'toshy_20220304_050607'):
            shutil.rmtree(os.path.join(backups_dir, name))
        status, printed = _run_once_more(update, copy_works=False)
        assert status == 1 and "No backup holds a 'toshy_config.py'." in printed, printed
        assert 'backup folder:' not in printed and 'cp -a' not in printed, printed
    return True


def test_two_failures_in_a_row_name_the_first_backup():
    with _Update(config_entry_wanted=True) as update:
        backups_dir = os.path.join(update.home, '.config', 'toshy_config_backups')
        assert _with_shutil('copytree', _disk_full_after_some_files, lambda: update.run('install')) == 1
        # Under an earlier time, as the second run may come within the same second
        first_backup = os.path.join(backups_dir, 'toshy_20240506_070809')
        os.rename(installer.cnfg.config_backup_dir_path, first_backup)
        for _attempt in ('second', 'third'):
            status, printed = _run_once_more(update, copy_works=False)
            assert status == 1, printed
            assert f"Your config file and preferences are in the backup folder: '{first_backup}'" in printed, printed
    return True


def test_failed_copy_of_a_first_install_names_no_backup():
    with _Update(old_install=False) as update:
        status = _with_shutil('copytree', _disk_full_after_some_files, lambda: update.run('user files'))
        printed = update.output.getvalue()
        assert status == 1 and 'Failed to copy the Toshy files' in printed, printed
        assert 'Run the installer again when the problem is solved.' in printed, printed
        assert 'backup folder:' not in printed and 'mkdir' not in printed and update.entries() == {}, printed
    return True


def main() -> int:
    test_fns = [
        test_entries_lead_into_the_new_files_before_the_next_step,
        test_unusable_autostart_folder_does_not_stop_the_install,
        test_unusable_autostart_folder_does_not_stop_the_tray_step,
        test_strays_in_the_checkout_do_not_matter,
        test_failed_copy_stops_and_names_the_backup,
        test_runs_after_a_failed_one_name_the_backup_with_the_config,
        test_two_failures_in_a_row_name_the_first_backup,
        test_failed_copy_of_a_first_install_names_no_backup,
    ]
    passed = 0
    for test_fn in test_fns:
        try:
            assert test_fn()
            passed += 1
            print(f'PASS: {test_fn.__name__}')
        except Exception as test_err:       # a test's own failure is reported, the rest still run
            print(f'FAIL: {test_fn.__name__}: {test_err}')
    print(f'{passed} of {len(test_fns)} passed')
    return 0 if passed == len(test_fns) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
