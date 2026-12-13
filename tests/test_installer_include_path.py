#!/usr/bin/env python3
"""
tests/test_installer_include_path.py

Tests for add_moved_header_dirs_to_C_INCLUDE_PATH() in 'setup_toshy.py': a subfolder of the
include root goes on C_INCLUDE_PATH when it holds the header the pip build includes and the
include root itself does not (openSUSE keeps 'xkbcommon/xkbcommon.h' under 'libxkbcommon/'
and 'wayland-client-core.h' under 'wayland/'). Not when the header is in the root, in both
places or in neither. An existing value is kept after the added folders, a folder already
on it is not added twice, and a value with a byte that is not valid UTF-8 does not break
the message. install_pip_packages() sets it before its first pip command.

The include root is a scratch folder here, never the real '/usr/include'.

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

XKB_HEADER = os.path.join('xkbcommon', 'xkbcommon.h')
WAYLAND_HEADER = 'wayland-client-core.h'


class _IncludeRoot:
    """A scratch include root with the named header files, C_INCLUDE_PATH set to a given
    value (or unset), and the installer's print() captured through a stub that encodes
    strictly, the way a terminal with a UTF-8 locale would. Puts everything back after."""

    def __init__(self, header_paths: 'list[str]', start_value: 'str | None' = None):
        self.header_paths = header_paths
        self.start_value = start_value
        self.printed: 'list[str]' = []

    def __enter__(self):
        self._saved_value = os.environ.get('C_INCLUDE_PATH')
        self._saved_print = installer.print
        self.root = tempfile.mkdtemp(prefix='toshy-include-test-')
        for rel_path in self.header_paths:
            full_path = os.path.join(self.root, rel_path)
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            with open(full_path, 'w') as header_file:
                header_file.write('/* stand-in header */\n')
        if self.start_value is None:
            os.environ.pop('C_INCLUDE_PATH', None)
        else:
            os.environ['C_INCLUDE_PATH'] = self.start_value

        def strict_print(*args, **kwargs):
            text = ' '.join(str(arg) for arg in args)
            text.encode('utf-8')        # raises on a lone surrogate, as a real terminal would
            self.printed.append(text)

        installer.print = strict_print
        return self

    def __exit__(self, *exc_info):
        installer.print = self._saved_print
        if self._saved_value is None:
            os.environ.pop('C_INCLUDE_PATH', None)
        else:
            os.environ['C_INCLUDE_PATH'] = self._saved_value
        shutil.rmtree(self.root, ignore_errors=True)
        return False

    def run(self) -> 'str | None':
        installer.add_moved_header_dirs_to_C_INCLUDE_PATH(include_root=self.root)
        return os.environ.get('C_INCLUDE_PATH')

    def sub(self, name: str) -> str:
        return os.path.join(self.root, name)


def test_both_headers_in_subfolders_only():
    """The openSUSE layout: both subfolders go on the path, xkbcommon first, as before."""
    with _IncludeRoot([os.path.join('libxkbcommon', XKB_HEADER),
                        os.path.join('wayland', WAYLAND_HEADER)]) as scratch:
        value = scratch.run()
        expected = f"{scratch.sub('libxkbcommon')}:{scratch.sub('wayland')}"
        assert value == expected and len(scratch.printed) == 1, os.environ.get('C_INCLUDE_PATH')
        return True


def test_headers_in_root_only():
    """The usual layout: nothing is set and nothing is printed."""
    with _IncludeRoot([XKB_HEADER, WAYLAND_HEADER]) as scratch:
        assert scratch.run() is None and scratch.printed == [], os.environ.get('C_INCLUDE_PATH')
        return True


def test_header_in_both_places():
    """The root already has the header, so its subfolder is not needed."""
    with _IncludeRoot([XKB_HEADER, os.path.join('libxkbcommon', XKB_HEADER),
                        WAYLAND_HEADER]) as scratch:
        assert scratch.run() is None, os.environ.get('C_INCLUDE_PATH')
        return True


def test_header_in_neither_place():
    """No header anywhere (package missing): nothing is added, the build reports it."""
    with _IncludeRoot([], start_value=None) as scratch:
        assert scratch.run() is None, os.environ.get('C_INCLUDE_PATH')
        return True


def test_mixed_layout_adds_only_the_moved_one():
    """xkbcommon moved, wayland in the root, and an unrelated file in 'wayland/'."""
    with _IncludeRoot([os.path.join('libxkbcommon', XKB_HEADER), WAYLAND_HEADER,
                        os.path.join('wayland', 'wayland-util.h')]) as scratch:
        assert scratch.run() == scratch.sub('libxkbcommon'), os.environ.get('C_INCLUDE_PATH')
        return True


def test_subfolder_without_the_header_is_not_added():
    """A 'libxkbcommon' folder that holds some other file does not count."""
    with _IncludeRoot([os.path.join('libxkbcommon', 'xkbcommon', 'xkbcommon-keysyms.h'),
                        WAYLAND_HEADER]) as scratch:
        assert scratch.run() is None, os.environ.get('C_INCLUDE_PATH')
        return True


def test_existing_value_kept_and_extended():
    """An existing value stays, after the added folders, in its own order."""
    start_value = '/opt/alpha/include:/srv/gamma/include:/opt/beta/include'
    with _IncludeRoot([os.path.join('libxkbcommon', XKB_HEADER),
                        os.path.join('wayland', WAYLAND_HEADER)], start_value) as scratch:
        value = scratch.run()
        expected = f"{scratch.sub('libxkbcommon')}:{scratch.sub('wayland')}:{start_value}"
        assert value == expected, os.environ.get('C_INCLUDE_PATH')
        return True


def test_folder_already_on_the_path_not_added_twice():
    """A second call, or a user who set it already, does not repeat a folder."""
    with _IncludeRoot([os.path.join('libxkbcommon', XKB_HEADER),
                        os.path.join('wayland', WAYLAND_HEADER)]) as scratch:
        os.environ['C_INCLUDE_PATH'] = f"/opt/delta/include:{scratch.sub('wayland')}"
        value = scratch.run()
        second_value = scratch.run()
        expected = f"{scratch.sub('libxkbcommon')}:/opt/delta/include:{scratch.sub('wayland')}"
        assert value == expected and second_value == expected, os.environ.get('C_INCLUDE_PATH')
        assert len(scratch.printed) == 1, scratch.printed
        return True


def test_non_utf8_existing_value_does_not_break_the_message():
    """A byte that is not valid UTF-8 arrives in os.environ as a lone surrogate."""
    odd_dir = os.fsdecode(b'/opt/caf\xe9/include')
    with _IncludeRoot([os.path.join('libxkbcommon', XKB_HEADER), WAYLAND_HEADER],
                        odd_dir) as scratch:
        try:
            value = scratch.run()
        except UnicodeEncodeError as encode_err:
            raise AssertionError(f'message raised {encode_err!r}')
        assert value == f"{scratch.sub('libxkbcommon')}:{odd_dir}", ascii(value)
        assert len(scratch.printed) == 1, scratch.printed
        return True


def test_install_pip_packages_sets_path_before_first_pip_command():
    """install_pip_packages() decides the include folders before it runs pip at all, so an
    existing venv (a reinstall) gets them too. External commands are recorded, not run."""
    calls: 'list[str]' = []
    scratch_dir = tempfile.mkdtemp(prefix='toshy-pip-order-test-')
    keymapper_dir = os.path.join(scratch_dir, 'keymapper-temp')
    os.makedirs(keymapper_dir)

    def fake_run(cmd, *args, **kwargs):
        calls.append('run: ' + ' '.join(cmd))
        return types.SimpleNamespace(returncode=0)

    fake_subprocess = types.SimpleNamespace(
        run=fake_run, check_output=lambda *args, **kwargs: '/scratch/include')
    fake_cnfg = types.SimpleNamespace(venv_path=os.path.join(scratch_dir, '.venv'),
                                        no_dbus_python=False, systemctl_present=True,
                                        keymapper_tmp_path=keymapper_dir, separator='=' * 20)
    names = ['subprocess', 'add_moved_header_dirs_to_C_INCLUDE_PATH', 'print',
                'show_task_completed_msg']
    saved_attrs = {name: getattr(installer, name) for name in names}
    saved_cnfg = getattr(installer, 'cnfg', None)
    saved_environ = dict(os.environ)
    try:
        installer.subprocess = fake_subprocess
        installer.add_moved_header_dirs_to_C_INCLUDE_PATH = (
            lambda *args, **kwargs: calls.append('include path'))
        installer.print = lambda *args, **kwargs: None
        installer.show_task_completed_msg = lambda: None
        installer.cnfg = fake_cnfg
        installer.install_pip_packages()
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

    assert calls.count('include path') == 1, calls
    first_pip = next(i for i, call in enumerate(calls) if call.startswith('run: '))
    assert calls.index('include path') < first_pip, calls
    assert len(calls) > 2, calls
    return True


def main():
    tests = [
        test_both_headers_in_subfolders_only,
        test_headers_in_root_only,
        test_header_in_both_places,
        test_header_in_neither_place,
        test_mixed_layout_adds_only_the_moved_one,
        test_subfolder_without_the_header_is_not_added,
        test_existing_value_kept_and_extended,
        test_folder_already_on_the_path_not_added_twice,
        test_non_utf8_existing_value_does_not_break_the_message,
        test_install_pip_packages_sets_path_before_first_pip_command,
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
