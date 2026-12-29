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
- When Toshy's files cannot be copied, or an old or new one cannot be moved, the installer says what
  failed and ends with status 1, with the old install, its venv included, as it was. When that cannot
  be put back either, it says that Toshy cannot run. Runs after one or more failed ones carry the
  user's customizations and preferences over.

Runnable standalone (accumulates a score in main) and collectable by pytest.
"""
__version__ = '20261226'

import io
import os
import sys
import errno
import shutil
import sqlite3
import builtins
import tempfile
import contextlib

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
            _write(os.path.join(self.toshy_dir, 'toshy_tray.py'), '# the old tray\n')
            _write(os.path.join(self.toshy_dir, '.venv', 'bin', 'python'), '# not a real one\n')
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
        # Else it names another folder than this home's '.config', which gets the entries too
        self.saved_config_home = os.environ.pop('XDG_CONFIG_HOME', None)
        self.new_run()
        return self

    def new_run(self):
        installer.cnfg = cnfg = installer.InstallerSettings()
        cnfg.toshy_dir_path = self.toshy_dir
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
        if self.saved_config_home is not None:
            os.environ['XDG_CONFIG_HOME'] = self.saved_config_home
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


def _copy_makes_nothing(source, dest, **kwargs):
    raise PermissionError(errno.EACCES, 'Permission denied', dest)


def _no_config_in_the_checkout(source, dest, **kwargs):
    os.makedirs(os.path.join(dest, 'scripts'))
    _write(os.path.join(dest, 'config-folder-README'), 'what is yours\n')


def _with_copytree(stand_in, action):
    """Run 'action' with a stand-in for shutil.copytree() where it writes into Toshy's folder. The
    backup's copy and the test's own keep the real one"""
    saved = shutil.copytree

    def for_the_toshy_folder(*args, **kwargs):
        is_toshy_folder = args[1].startswith(installer.cnfg.toshy_dir_path + os.sep)
        return (stand_in if is_toshy_folder else saved)(*args, **kwargs)

    shutil.copytree = for_the_toshy_folder
    try:
        return action()
    finally:
        shutil.copytree = saved


def _with_rename_refused(names, action):
    """Run 'action' while these paths inside Toshy's folder cannot be moved to another place"""
    saved = os.rename
    refused = {os.path.join(installer.cnfg.toshy_dir_path, name) for name in names}

    def refuse_some(source, dest):
        if source in refused:
            raise PermissionError(errno.EACCES, 'Permission denied', source)
        saved(source, dest)

    os.rename = refuse_some
    try:
        return action()
    finally:
        os.rename = saved


def _everything_in(folder):
    """{path inside 'folder': content of a file, target of a link, None for a folder}"""
    found = {}
    for place, folders, names in os.walk(folder):
        for name in folders + names:
            path = os.path.join(place, name)
            if os.path.islink(path):
                found[os.path.relpath(path, folder)] = os.readlink(path)
            elif os.path.isdir(path):
                found[os.path.relpath(path, folder)] = None
            else:
                with open(path, 'rb') as file:
                    found[os.path.relpath(path, folder)] = file.read()
    return found


def _remove_backup():
    """This run's backup, as the next run may come within the same second and use the same name"""
    for place, _folders, _names in os.walk(installer.cnfg.config_backup_dir_path):
        os.chmod(place, 0o755)      # a folder without write permission is one in the backup, too
    shutil.rmtree(installer.cnfg.config_backup_dir_path)


def _assert_next_run_works(update, label):
    update.new_run()
    assert update.run('install') == 'next step', (label, update.output.getvalue())
    with open(os.path.join(update.toshy_dir, 'toshy_config.py'), encoding='utf-8') as file:
        config_text = file.read()
    assert '# new default' in config_text and "my_terms = ['foot', 'kitty', 'st']" in config_text, label
    # Only this entry, as the preferences say
    assert sorted(update.entries()) == [KICKSTART_ENTRY] and 'dangling' not in update.entries().values(), label


COPY_FAILURES = {
    'disk full':        (_disk_full_after_some_files, ['No space left on device', 'the first of 3 problems']),
    'nothing made':     (_copy_makes_nothing, ['Permission denied']),
    'config missing':   (_no_config_in_the_checkout, ['No such file or directory', 'toshy_config.py']),
}


def test_failed_copy_stops_and_leaves_the_old_install():
    for label, (stand_in, reasons) in COPY_FAILURES.items():
        with _Update(config_entry_wanted=False) as update:
            _write(os.path.join(update.toshy_dir, 'own_terminals.py'), "names = ['foot']\n")
            before, inode_before = _everything_in(update.toshy_dir), os.stat(update.toshy_dir).st_ino
            status = _with_copytree(stand_in, lambda: update.run('install'))
            printed = update.output.getvalue()
            assert status == 1, (label, status, printed)
            assert 'Failed to copy the Toshy files' in printed, (label, printed)
            assert all(reason in printed for reason in reasons), (label, printed)
            assert f"Your own files in '{update.toshy_dir}' were not changed." in printed, (label, printed)
            assert 'Toshy files installed' not in printed, (label, printed)
            assert _everything_in(update.toshy_dir) == before, label
            assert os.stat(update.toshy_dir).st_ino == inode_before, label
            assert 'dangling' not in update.entries().values(), (label, update.entries())
            _remove_backup()
            _assert_next_run_works(update, label)
    return True


STAGE = '.update-in-progress'
# In the order of the moves: the first, some in the middle, the last old one, and then the new ones
OLDER_LAYOUT_MOVES = ('scripts', '.venv', 'desktop', 'toshy_tray.py', f'{STAGE}/app', f'{STAGE}/README',
                        f'{STAGE}/toshy_config.py')
NEW_LAYOUT_MOVES = ('app', 'README', '.venv', f'{STAGE}/scripts', f'{STAGE}/toshy_config.py')


def _older_or_new_layout(update, layout):
    if layout == 'older':
        _write(os.path.join(update.toshy_dir, 'scripts', 'tshysvc-config'), 'old\n')
        _write(os.path.join(update.toshy_dir, '__pycache__', 'toshy_tray.cpython-312.pyc'), 'old\n')
    else:
        assert update.run('install') == 'next step', update.output.getvalue()
        _remove_backup()
        _write(os.path.join(update.toshy_dir, '.venv', 'bin', 'python'), '# not a real one\n')
        update.new_run()
    _write(os.path.join(update.toshy_dir, 'own_terminals.py'), "names = ['foot']\n")


def test_refused_move_puts_the_old_version_back():
    for layout, names in (('older', OLDER_LAYOUT_MOVES), ('new', NEW_LAYOUT_MOVES)):
        for name in names:
            label = (layout, name)
            with _Update(config_entry_wanted=False) as update:
                _older_or_new_layout(update, layout)
                before, printed_before = _everything_in(update.toshy_dir), len(update.output.getvalue())
                status = _with_rename_refused([name], lambda: update.run('install'))
                printed = update.output.getvalue()[printed_before:]
                assert status == 1 and 'Failed to replace the Toshy files' in printed, (label, status, printed)
                assert 'Permission denied' in printed and 'Toshy files installed' not in printed, (label, printed)
                assert 'were not changed.' in printed and 'Toshy cannot run' not in printed, (label, printed)
                assert _everything_in(update.toshy_dir) == before, label
                _remove_backup()
                _assert_next_run_works(update, label)
                assert sorted(os.listdir(update.toshy_dir)) == sorted(
                    ['README', 'app', 'scripts', 'toshy_config.py', 'own_terminals.py', DB_NAME]), label
    return True


def test_folder_without_write_permission_is_such_a_move():
    with _Update(config_entry_wanted=False) as update:
        _older_or_new_layout(update, 'older')
        cache_dir = os.path.join(update.toshy_dir, '__pycache__')
        before = _everything_in(update.toshy_dir)
        os.chmod(cache_dir, 0o555)
        try:
            assert update.run('install') == 1, update.output.getvalue()
        finally:
            os.chmod(cache_dir, 0o755)
        assert "/__pycache__'" in update.output.getvalue(), update.output.getvalue()
        assert _everything_in(update.toshy_dir) == before
        _remove_backup()
        _assert_next_run_works(update, 'made writable')
    return True


def test_old_version_that_cannot_be_put_back_is_said():
    with _Update(config_entry_wanted=False) as update:
        _older_or_new_layout(update, 'older')
        before = _everything_in(update.toshy_dir)
        status = _with_rename_refused(['desktop', f'{STAGE}/old/scripts'], lambda: update.run('install'))
        printed = update.output.getvalue()
        assert status == 1 and 'Toshy cannot run until the installer has succeeded.' in printed, printed
        after = _everything_in(update.toshy_dir)
        for users_file in ('toshy_config.py', 'own_terminals.py', DB_NAME):
            assert after[users_file] == before[users_file], users_file
        _remove_backup()
        _assert_next_run_works(update, 'after a failed return')
    return True


def test_leftover_that_cannot_be_removed_is_named():
    with _Update(config_entry_wanted=False) as update:
        locked_dir = os.path.join(update.toshy_dir, STAGE, 'old', 'app', '__pycache__')
        _write(os.path.join(locked_dir, 'logger.cpython-312.pyc'), 'old\n')
        os.chmod(locked_dir, 0o555)
        try:
            assert update.run('install') == 1, update.output.getvalue()
        finally:
            os.chmod(locked_dir, 0o755)
        printed = update.output.getvalue()
        assert f"Remove it by hand: '{os.path.join(update.toshy_dir, STAGE)}'" in printed, printed
        assert 'Permission denied' in printed and 'Failed to copy' not in printed, printed
        _remove_backup()
        _assert_next_run_works(update, 'made writable')
    return True


def test_runs_after_several_failed_ones_carry_everything_over():
    with _Update(config_entry_wanted=False) as update:
        before = _everything_in(update.toshy_dir)
        for label in ('disk full', 'config missing', 'nothing made', 'disk full'):
            update.new_run()
            assert _with_copytree(COPY_FAILURES[label][0], lambda: update.run('install')) == 1, label
            assert _everything_in(update.toshy_dir) == before, label
            _remove_backup()
        _assert_next_run_works(update, 'after four')
    return True


def test_failed_copy_of_a_first_install():
    with _Update(old_install=False) as update:
        status = _with_copytree(_disk_full_after_some_files, lambda: update.run('user files'))
        printed = update.output.getvalue()
        assert status == 1 and 'Failed to copy the Toshy files' in printed, printed
        assert 'Run the installer again when the problem is solved.' in printed, printed
        assert os.listdir(update.toshy_dir) == [] and update.entries() == {}, printed
        update.new_run()
        assert update.run('user files') == 'next step', update.output.getvalue()
    return True


def main() -> int:
    test_fns = [
        test_entries_lead_into_the_new_files_before_the_next_step,
        test_unusable_autostart_folder_does_not_stop_the_install,
        test_unusable_autostart_folder_does_not_stop_the_tray_step,
        test_strays_in_the_checkout_do_not_matter,
        test_failed_copy_stops_and_leaves_the_old_install,
        test_refused_move_puts_the_old_version_back,
        test_folder_without_write_permission_is_such_a_move,
        test_old_version_that_cannot_be_put_back_is_said,
        test_leftover_that_cannot_be_removed_is_named,
        test_runs_after_several_failed_ones_carry_everything_over,
        test_failed_copy_of_a_first_install,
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
