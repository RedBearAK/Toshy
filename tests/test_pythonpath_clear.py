#!/usr/bin/env python3
"""
tests/test_pythonpath_clear.py

Tests for clear_PYTHONPATH_for_pip() in 'setup_toshy.py': a PYTHONPATH value the user had set
is removed from the installer's environment before the pip steps, and the one line it prints
names the value. With no value nothing is printed, and an empty value is removed without a
line. install_pip_packages() calls it before its first pip command and no longer points
PYTHONPATH at the venv Python's header folder.

'setup_toshy.py' is imported as a module the same way 'tests/test_installer_include_path.py'
does it: the logger is stubbed first, and the environment, print(), sys.path and sys.prefix
are put back right after the import. Each test saves and restores os.environ.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261220'

import os
import ast
import sys
import types
import builtins
import tempfile
import shutil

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

INSTALLER_PATH = os.path.join(REPO_DIR, 'setup_toshy.py')

# Varied user values: a path with a space, two paths joined by a colon, a relative path,
# and one with a trailing colon (an empty element, which means the current folder).
USER_VALUES = [
    '/home/someone/My Modules',
    '/opt/site-extras:/usr/local/lib/python-shared',
    'vendor/lib',
    '/srv/py-tools/lib:',
]


def _run_clear(start_value: 'str | None') -> 'tuple[list[str], str | None, bool]':
    """Run clear_PYTHONPATH_for_pip() with PYTHONPATH set to start_value (or unset).
    Returns the printed lines, the value after the call (None when absent) and whether
    the key is in os.environ afterwards. Puts os.environ and print() back."""
    printed: 'list[str]' = []
    saved_environ = dict(os.environ)
    saved_print = installer.print
    try:
        if start_value is None:
            os.environ.pop('PYTHONPATH', None)
        else:
            os.environ['PYTHONPATH'] = start_value
        installer.print = lambda *args, **kwargs: printed.append(' '.join(str(a) for a in args))
        installer.clear_PYTHONPATH_for_pip()
        after_value = os.environ.get('PYTHONPATH')
        key_present = 'PYTHONPATH' in os.environ
    finally:
        installer.print = saved_print
        os.environ.clear()
        os.environ.update(saved_environ)
    return printed, after_value, key_present


def test_user_value_removed_and_named():
    """Each user value is removed, and the one printed line names it in single quotes."""
    for value in USER_VALUES:
        printed, after_value, key_present = _run_clear(value)
        assert after_value is None and not key_present, (value, after_value)
        assert len(printed) == 1, (value, printed)
        assert f"'{value}'" in printed[0], (value, printed)
        assert 'PYTHONPATH' in printed[0], printed
    return True


def test_no_value_prints_nothing():
    """With no PYTHONPATH there is nothing to clear: no line, no error, still absent."""
    printed, after_value, key_present = _run_clear(None)
    assert printed == [], printed
    assert after_value is None and not key_present
    return True


def test_empty_value_removed_silently():
    """An empty value adds nothing to the module path: it is removed without a line."""
    printed, after_value, key_present = _run_clear('')
    assert printed == [], printed
    assert not key_present, after_value
    return True


def test_value_not_left_anywhere_in_environ():
    """After the call the removed value does not appear in any environment variable."""
    marker_value = '/tmp/stray module dir:./relative-extras'
    saved_environ = dict(os.environ)
    saved_print = installer.print
    try:
        os.environ['PYTHONPATH'] = marker_value
        installer.print = lambda *args, **kwargs: None
        installer.clear_PYTHONPATH_for_pip()
        leftovers = [key for key, value in os.environ.items() if marker_value in value]
    finally:
        installer.print = saved_print
        os.environ.clear()
        os.environ.update(saved_environ)
    assert leftovers == [], leftovers
    return True


def _install_pip_packages_node() -> 'ast.FunctionDef':
    with open(INSTALLER_PATH, encoding='utf-8') as installer_file:
        tree = ast.parse(installer_file.read())
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == 'install_pip_packages':
            return node
    raise AssertionError('install_pip_packages() not found in setup_toshy.py')


def test_source_no_pythonpath_assignment():
    """install_pip_packages() no longer assigns os.environ['PYTHONPATH']."""
    func_node = _install_pip_packages_node()
    for node in ast.walk(func_node):
        if isinstance(node, (ast.Assign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if (isinstance(target, ast.Subscript)
                        and isinstance(target.slice, ast.Constant)
                        and target.slice.value == 'PYTHONPATH'):
                    raise AssertionError(f'PYTHONPATH assigned at line {node.lineno}')
    return True


def test_source_clear_called_before_first_pip_command():
    """install_pip_packages() calls clear_PYTHONPATH_for_pip() before the first line that
    mentions the venv's pip, by source line."""
    func_node = _install_pip_packages_node()
    clear_lines = [node.lineno for node in ast.walk(func_node)
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == 'clear_PYTHONPATH_for_pip']
    pip_lines = [node.lineno for node in ast.walk(func_node)
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == 'run']
    assert len(clear_lines) == 1, clear_lines
    assert pip_lines, 'no subprocess.run call found in install_pip_packages()'
    assert clear_lines[0] < min(pip_lines), (clear_lines, pip_lines)
    return True


def test_install_pip_packages_runs_pip_without_pythonpath():
    """Run install_pip_packages() with external commands recorded, not run: a user value is
    gone before the first pip command, at every pip command, and afterwards."""
    calls: 'list[str]' = []
    seen_values: 'list[str | None]' = []
    scratch_dir = tempfile.mkdtemp(prefix='toshy-pythonpath-test-')
    keymapper_dir = os.path.join(scratch_dir, 'keymapper-temp')
    os.makedirs(keymapper_dir)

    def fake_run(cmd, *args, **kwargs):
        calls.append('run: ' + ' '.join(cmd))
        env = kwargs.get('env') or os.environ
        seen_values.append(env.get('PYTHONPATH'))
        return types.SimpleNamespace(returncode=0)

    fake_subprocess = types.SimpleNamespace(
        run=fake_run, check_output=lambda *args, **kwargs: '/scratch/include/python3.14')
    fake_cnfg = types.SimpleNamespace(venv_path=os.path.join(scratch_dir, '.venv'),
                                        no_dbus_python=False, systemctl_present=True,
                                        keymapper_tmp_path=keymapper_dir, separator='=' * 20)
    names = ['subprocess', 'add_moved_header_dirs_to_C_INCLUDE_PATH', 'print',
                'show_task_completed_msg']
    saved_attrs = {name: getattr(installer, name) for name in names}
    saved_cnfg = getattr(installer, 'cnfg', None)
    saved_environ = dict(os.environ)
    try:
        os.environ['PYTHONPATH'] = '/home/someone/My Modules:./extras'
        installer.subprocess = fake_subprocess
        installer.add_moved_header_dirs_to_C_INCLUDE_PATH = lambda *args, **kwargs: None
        installer.print = lambda *args, **kwargs: None
        installer.show_task_completed_msg = lambda: None
        installer.cnfg = fake_cnfg
        installer.install_pip_packages()
        after_present = 'PYTHONPATH' in os.environ
    finally:
        for name, value in saved_attrs.items():
            setattr(installer, name, value)
        if saved_cnfg is None:
            del installer.cnfg
        else:
            installer.cnfg = saved_cnfg
        os.environ.clear()
        os.environ.update(saved_environ)
        shutil.rmtree(scratch_dir, ignore_errors=True)

    assert calls, 'no pip command was run'
    assert seen_values == [None] * len(calls), seen_values
    assert not after_present
    return True


def main():
    tests = [
        test_user_value_removed_and_named,
        test_no_value_prints_nothing,
        test_empty_value_removed_silently,
        test_value_not_left_anywhere_in_environ,
        test_source_no_pythonpath_assignment,
        test_source_clear_called_before_first_pip_command,
        test_install_pip_packages_runs_pip_without_pythonpath,
    ]
    passed = 0
    for test in tests:
        result = test()
        print(f"{'PASS' if result else 'FAIL'}: {test.__name__}")
        passed += bool(result)
    print(f'\n{passed}/{len(tests)} passed')
    return 0 if passed == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
