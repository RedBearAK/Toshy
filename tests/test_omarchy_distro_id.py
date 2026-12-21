#!/usr/bin/env python3
"""
tests/test_omarchy_distro_id.py

Checks that the installer takes Omarchy ('ID=omarchy', 'ID_LIKE=arch' in its os-release) as an
Arch-based distro, next to two Arch siblings of other shapes, and that a distro ID it does not
know still stops with the "does not know how to handle distro" error, even with 'ID_LIKE=arch'.

Each case feeds os-release lines to the environment detector the installer uses
('toshy_common/env_context.py'), with its release file reader patched so the host's release
files are never read, and then puts the detected ID through the installer's own decisions:
the supported-ID check of the main sequence, the package list group lookup of
install_distro_pkgs(), and the package manager dispatch map of PackageManagerGroups. Nothing
is installed: the dispatch map is only read, and for the unknown ID the error function runs
with the installer's error(), print() and safe_shutdown() replaced by recorders.

'setup_toshy.py' is imported as a module the same way 'tests/test_arch_distro_lists_in_step.py'
does it: the logger is stubbed first, and the environment, print(), sys.path and sys.prefix
are put back right after the import.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261221'

import os
import sys
import types
import builtins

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

from toshy_common.env_context import EnvironmentInfo


OMARCHY_OS_RELEASE = [
    'NAME="Omarchy"',
    'PRETTY_NAME="Omarchy"',
    'ID=omarchy',
    'ID_LIKE=arch',
    'BUILD_ID=rolling',
    'HOME_URL="https://omarchy.org/"',
]

CACHYOS_OS_RELEASE = [
    'NAME="CachyOS Linux"',
    'PRETTY_NAME="CachyOS"',
    'ID=cachyos',
    'BUILD_ID=rolling',
]

# Quoted ID and the fields out of the usual order
GARUDA_OS_RELEASE = [
    'ID_LIKE=arch',
    'ID="garuda"',
    'NAME="Garuda Linux"',
    'PRETTY_NAME="Garuda Linux"',
]

# An ID the installer does not know, with 'ID_LIKE=arch': the installer does not fall back
# to 'ID_LIKE', so this must still get the error.
UNKNOWN_OS_RELEASE = [
    'NAME="Driftwood Linux"',
    'ID=driftwood',
    'ID_LIKE=arch',
    'BUILD_ID=rolling',
]


class _ShutdownCalled(Exception):
    """Raised by the safe_shutdown() stand-in instead of leaving the process."""


def _detected_id_and_version(os_release_lines):
    """The distro ID and version the detector finds in 'os_release_lines' as '/etc/os-release'."""
    original_reader = EnvironmentInfo.__dict__['read_release_files']
    EnvironmentInfo.read_release_files = lambda self: {}
    try:
        detector = EnvironmentInfo()
    finally:
        EnvironmentInfo.read_release_files = original_reader
    detector.release_files = {'/etc/os-release': list(os_release_lines)}
    detector._get_distro_name()
    detector._get_distro_id()
    detector._get_distro_version()
    return detector.DISTRO_ID, detector.DISTRO_VER


def _installer_package_group(distro_id):
    """The package list group install_distro_pkgs() picks for 'distro_id', or None."""
    for group, distros in installer.distro_groups_map.items():
        if distro_id in distros:
            return group
    return None


def _installer_dispatch_method(distro_id):
    """The package manager method PackageManagerGroups dispatches 'distro_id' to, or None."""
    for distro_list, installer_method in installer.PackageManagerGroups().dispatch_map.items():
        if distro_id in distro_list:
            return installer_method
    return None


def _assert_pacman_route(os_release_lines, expected_id):
    distro_id, distro_ver = _detected_id_and_version(os_release_lines)
    assert (distro_id, distro_ver) == (expected_id, 'arch_btw'), (distro_id, distro_ver)
    assert distro_id in installer.get_supported_distro_ids_lst(), distro_id
    assert _installer_package_group(distro_id) == 'arch-based', _installer_package_group(distro_id)
    method = _installer_dispatch_method(distro_id)
    assert method is installer.PackageInstallDispatcher.install_on_pacman_distro, method


def test_omarchy_takes_the_pacman_route():
    _assert_pacman_route(OMARCHY_OS_RELEASE, 'omarchy')
    return True


def test_cachyos_without_id_like_takes_the_pacman_route():
    _assert_pacman_route(CACHYOS_OS_RELEASE, 'cachyos')
    return True


def test_garuda_with_quoted_id_takes_the_pacman_route():
    _assert_pacman_route(GARUDA_OS_RELEASE, 'garuda')
    return True


def test_unknown_id_with_arch_id_like_gets_the_error():
    distro_id, _distro_ver = _detected_id_and_version(UNKNOWN_OS_RELEASE)
    assert distro_id == 'driftwood', distro_id
    assert distro_id not in installer.get_supported_distro_ids_lst(), distro_id
    assert _installer_package_group(distro_id) is None
    assert _installer_dispatch_method(distro_id) is None

    error_lines = []
    shutdown_codes = []

    def _record_shutdown(exit_code):
        shutdown_codes.append(exit_code)
        raise _ShutdownCalled()

    saved = (installer.env_ctx, installer.error, installer.safe_shutdown, builtins.print)
    installer.env_ctx = installer.env_ctx.replace(DISTRO_ID=distro_id)
    installer.error = lambda message, *args, **kwargs: error_lines.append(message)
    installer.safe_shutdown = _record_shutdown
    builtins.print = lambda *args, **kwargs: None
    try:
        try:
            installer.exit_with_invalid_distro_error()
        except _ShutdownCalled:
            pass
    finally:
        installer.env_ctx, installer.error, installer.safe_shutdown, builtins.print = saved

    assert shutdown_codes == [1], shutdown_codes
    assert error_lines == [
        'ERROR: Installer does not know how to handle distro: "driftwood"'], error_lines
    return True


def main():
    tests = [
        test_omarchy_takes_the_pacman_route,
        test_cachyos_without_id_like_takes_the_pacman_route,
        test_garuda_with_quoted_id_takes_the_pacman_route,
        test_unknown_id_with_arch_id_like_gets_the_error,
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
