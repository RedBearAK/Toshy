#!/usr/bin/env python3
"""
tests/test_installer_sqlite_import.py

Tests for the 'sqlite3' import in 'setup_toshy.py' (ALT Linux ships the module in its own
package): import_sqlite3_module() returns None with an error naming the package when the
module is missing, and the two autostart steps that read the preferences database then use
their default and say so; with the module there they still read the stored preference, and
without a database they do not import it at all.

'setup_toshy.py' is imported as a module the same way 'tests/test_installer_tmp_dir.py'
does it: the logger is stubbed first, and the environment, print(), sys.path and sys.prefix
are put back right after the import.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261213'

import os
import sys
import types
import sqlite3
import shutil
import builtins
import tempfile

REPO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, REPO_DIR)
sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo

_fake_logger = types.ModuleType('toshy_common.logger')
_fake_logger.debug = lambda *args, **kwargs: None
_fake_logger.error = lambda *args, **kwargs: None
_fake_logger.warn = lambda *args, **kwargs: None
_fake_logger.info = lambda *args, **kwargs: None
_fake_logger.VERBOSE = False
_fake_logger.FLUSH = False
sys.modules['toshy_common.logger'] = _fake_logger

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
import setup_toshy as installer
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix


class _Patched:
    """Sets attributes on the installer module for one test and puts them back after."""

    _missing = object()     # 'cnfg' exists only after main() has run

    def __init__(self, **attrs):
        self.attrs = attrs

    def __enter__(self):
        self.saved = {name: getattr(installer, name, self._missing) for name in self.attrs}
        for name, value in self.attrs.items():
            setattr(installer, name, value)
        return self

    def __exit__(self, *exc_info):
        for name, value in self.saved.items():
            if value is self._missing:
                delattr(installer, name)
            else:
                setattr(installer, name, value)
        return False


########################################################################################
# import_sqlite3_module() and the two autostart readers

class _PrefsHome:
    """A scratch home with '.config/toshy/toshy_user_preferences.sqlite' (a real database
    holding the given preferences, or an empty file), the installer's home and autostart
    paths pointed at it, and its error() and print() captured. With 'hide_sqlite3', the
    'sqlite3' module cannot be imported while the test runs."""

    def __init__(self, prefs: 'dict | None' = None, hide_sqlite3: bool = False):
        self.prefs = prefs
        self.hide_sqlite3 = hide_sqlite3
        self.errors: 'list[str]' = []
        self.printed: 'list[str]' = []

    def __enter__(self):
        self.home = tempfile.mkdtemp(prefix='toshy-prefs-test-')
        toshy_dir = os.path.join(self.home, '.config', 'toshy')
        os.makedirs(os.path.join(toshy_dir, 'desktop-files'))
        self.db_path = os.path.join(toshy_dir, 'toshy_user_preferences.sqlite')
        if self.prefs is None:
            open(self.db_path, 'w').close()
        else:
            with sqlite3.connect(self.db_path) as cnxn:
                cnxn.execute('CREATE TABLE config_preferences (name TEXT, value TEXT)')
                cnxn.executemany('INSERT INTO config_preferences VALUES (?, ?)',
                                    list(self.prefs.items()))
            cnxn.close()
        self.autostart_dir = os.path.join(self.home, '.config', 'autostart')
        fake_cnfg = types.SimpleNamespace(separator='=' * 20, toshy_dir_path=toshy_dir,
                                            autostart_tray_icon=True)
        self.patch = _Patched(home_dir=self.home, autostart_dir_path=self.autostart_dir,
                                cnfg=fake_cnfg,
                                error=lambda msg, *args, **kwargs: self.errors.append(msg),
                                print=lambda *args, **kwargs: self.printed.append(
                                    ' '.join(str(arg) for arg in args)),
                                show_task_completed_msg=lambda: None)
        self.patch.__enter__()
        self.saved_module = sys.modules.get('sqlite3')
        if self.hide_sqlite3:
            sys.modules['sqlite3'] = None       # makes 'import sqlite3' raise ImportError
        return self

    def __exit__(self, *exc_info):
        if self.hide_sqlite3:
            sys.modules['sqlite3'] = self.saved_module
        self.patch.__exit__(*exc_info)
        shutil.rmtree(self.home, ignore_errors=True)
        return False

    def link(self, file_name: str) -> str:
        return os.path.join(self.autostart_dir, file_name)


def test_import_sqlite3_module_present():
    with _PrefsHome() as scratch:
        module = installer.import_sqlite3_module()
        assert module is sqlite3 and scratch.errors == [], scratch.errors
    return True


def test_import_sqlite3_module_missing_names_the_package():
    with _PrefsHome(hide_sqlite3=True) as scratch:
        module = installer.import_sqlite3_module()
        assert module is None, module
        joined = '\n'.join(scratch.errors)
        assert "'sqlite3'" in joined and "'python3-modules-sqlite3'" in joined, joined
    return True


def test_config_autostart_defaults_when_sqlite3_missing():
    """The preference says 'false', but without sqlite3 it cannot be read: default on."""
    with _PrefsHome({'autostart_config_nonsystemd': 'false'}, hide_sqlite3=True) as scratch:
        installer.autostart_config_nonsystemd()
        assert any('python3-modules-sqlite3' in msg for msg in scratch.errors), scratch.errors
        assert any('Defaulting to enabling config autostart' in line
                    for line in scratch.printed), scratch.printed
        assert os.path.islink(scratch.link('Toshy_Config_Autostart.desktop')), scratch.printed
    return True


def test_tray_autostart_defaults_when_sqlite3_missing():
    with _PrefsHome({'autoload_tray_icon': 'false'}, hide_sqlite3=True) as scratch:
        installer.autostart_tray_icon()
        assert any('python3-modules-sqlite3' in msg for msg in scratch.errors), scratch.errors
        assert any('Defaulting to enabling autostart of tray icon' in line
                    for line in scratch.printed), scratch.printed
        assert os.path.islink(scratch.link('Toshy_Tray.desktop')), scratch.printed
    return True


def test_readers_still_read_the_preference_with_sqlite3():
    """With the module there, a stored 'false' is honoured by both readers."""
    prefs = {'autostart_config_nonsystemd': 'false', 'autoload_tray_icon': 'False',
                'some_other_pref': 'true'}
    with _PrefsHome(prefs) as scratch:
        installer.autostart_config_nonsystemd()
        installer.autostart_tray_icon()
        assert scratch.errors == [], scratch.errors
        assert not os.path.lexists(scratch.link('Toshy_Config_Autostart.desktop'))
        assert not os.path.lexists(scratch.link('Toshy_Tray.desktop'))
        assert installer.cnfg.autostart_tray_icon is False
    return True


def test_readers_without_database_need_no_sqlite3():
    """No database file: the module is not imported at all, and nothing is reported."""
    with _PrefsHome(hide_sqlite3=True) as scratch:
        os.remove(scratch.db_path)
        installer.autostart_config_nonsystemd()
        installer.autostart_tray_icon()
        assert scratch.errors == [], scratch.errors
        assert os.path.islink(scratch.link('Toshy_Config_Autostart.desktop'))
        assert os.path.islink(scratch.link('Toshy_Tray.desktop'))
    return True


def main():
    tests = [
        test_import_sqlite3_module_present,
        test_import_sqlite3_module_missing_names_the_package,
        test_config_autostart_defaults_when_sqlite3_missing,
        test_tray_autostart_defaults_when_sqlite3_missing,
        test_readers_still_read_the_preference_with_sqlite3,
        test_readers_without_database_need_no_sqlite3,
    ]
    passed = 0
    for test in tests:
        try:
            result = test()
        except AssertionError as assert_err:
            print(f'  {assert_err!a}')
            result = False
        print(f"{'PASS' if result else 'FAIL'}: {test.__name__}")
        passed += bool(result)
    print(f'\n{passed}/{len(tests)} passed')
    return 0 if passed == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
