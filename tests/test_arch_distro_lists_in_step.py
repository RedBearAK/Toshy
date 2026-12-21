#!/usr/bin/env python3
"""
tests/test_arch_distro_lists_in_step.py

Checks that the Arch distros known to the installer and to the environment detector stay in
step, and that the detector's version fallback for them works.

The installer's distro_groups_map['arch-based'] in 'setup_toshy.py' is compared with
ARCH_DISTRO_IDS in 'toshy_common/env_context.py', the list of distros whose version falls back
to 'arch_btw' when the release files give none. Each installer ID goes through the detector's
own ID logic (its rename table included) first, so the comparison uses the name the detector
would store for that distro; an ID with no counterpart fails the test with both files named.

The behaviour cases feed os-release contents to the detector: CachyOS, EndeavourOS (with
'ID_LIKE=arch') and Artix without a version get 'arch_btw', Manjaro with a 'VERSION_ID' keeps
that version, and a distro outside the group without a version gets 'none_detected'. The
detector's release file reader is patched, so the host's release files are never read.

'setup_toshy.py' is imported as a module the same way 'tests/test_installer_leap_version.py'
does it: the logger is stubbed first, and the environment, print(), sys.path and sys.prefix
are put back right after the import.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261220'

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

from toshy_common import env_context
from toshy_common.env_context import EnvironmentInfo


INSTALLER_FILE = 'setup_toshy.py'
DETECTOR_FILE = 'toshy_common/env_context.py'


def _detector_for(os_release_lines):
    """An EnvironmentInfo that sees only 'os_release_lines' as '/etc/os-release'."""
    original_reader = EnvironmentInfo.__dict__['read_release_files']
    EnvironmentInfo.read_release_files = lambda self: {}
    try:
        detector = EnvironmentInfo()
    finally:
        EnvironmentInfo.read_release_files = original_reader
    detector.release_files = {'/etc/os-release': list(os_release_lines)}
    return detector


def _detected_id_and_version(os_release_lines):
    """Run the detector's name, ID and version steps on 'os_release_lines'."""
    detector = _detector_for(os_release_lines)
    detector._get_distro_name()
    detector._get_distro_id()
    detector._get_distro_version()
    return detector.DISTRO_ID, detector.DISTRO_VER, detector.distro_mjr_ver


def _detector_name_for(installer_id):
    """The distro ID the detector stores for an os-release that says 'ID=<installer_id>'."""
    detector = _detector_for([f'ID={installer_id}'])
    detector._get_distro_name()
    detector._get_distro_id()
    return detector.DISTRO_ID


def test_installer_arch_group_has_detector_counterparts():
    installer_ids = installer.distro_groups_map['arch-based']
    assert installer_ids, f"no 'arch-based' IDs found in '{INSTALLER_FILE}'"
    missing_lst = []
    for installer_id in installer_ids:
        detector_name = _detector_name_for(installer_id)
        if detector_name not in env_context.ARCH_DISTRO_IDS:
            missing_lst.append(f"'{installer_id}' (detector name '{detector_name}')")
    assert not missing_lst, (
        f"IDs in distro_groups_map['arch-based'] in '{INSTALLER_FILE}' have no counterpart in "
        f"ARCH_DISTRO_IDS in '{DETECTOR_FILE}': {', '.join(missing_lst)}")
    return True


def test_cachyos_without_version():
    os_release_lines = [
        'NAME="CachyOS Linux"',
        'PRETTY_NAME="CachyOS"',
        'ID=cachyos',
        'BUILD_ID=rolling',
        'ANSI_COLOR="38;2;23;147;209"',
        'HOME_URL="https://cachyos.org/"',
        'LOGO=cachyos',
    ]
    result = _detected_id_and_version(os_release_lines)
    assert result == ('cachyos', 'arch_btw', 'arch_btw'), result
    return True


def test_endeavouros_with_id_like_without_version():
    os_release_lines = [
        'NAME="EndeavourOS"',
        'PRETTY_NAME=EndeavourOS',
        'ID=endeavouros',
        'ID_LIKE=arch',
        'BUILD_ID=2025.03.19',
    ]
    result = _detected_id_and_version(os_release_lines)
    assert result == ('endeavouros', 'arch_btw', 'arch_btw'), result
    return True


def test_artix_without_version_fields_out_of_order():
    os_release_lines = [
        'ID="artix"',
        'HOME_URL="https://artixlinux.org/"',
        'NAME="Artix Linux"',
        'PRETTY_NAME="Artix Linux"',
    ]
    result = _detected_id_and_version(os_release_lines)
    assert result == ('artix', 'arch_btw', 'arch_btw'), result
    return True


def test_manjaro_version_id_is_used():
    os_release_lines = [
        'NAME="Manjaro Linux"',
        'PRETTY_NAME="Manjaro Linux"',
        'ID=manjaro',
        'ID_LIKE=arch',
        'VERSION_ID=25.1.0',
        'BUILD_ID=rolling',
    ]
    detector = _detector_for(os_release_lines)
    detector._get_distro_name()
    detector._get_distro_id()
    detector._get_distro_version()
    result = (detector.DISTRO_ID, detector.DISTRO_VER, detector.distro_mnr_ver)
    assert result == ('manjaro', '25.1.0', '1'), result
    return True


def test_distro_outside_group_without_version():
    os_release_lines = [
        'NAME="Void"',
        'ID="void"',
        'ID_LIKE="arch"',
        'BUILD_ID="rolling"',
    ]
    result = _detected_id_and_version(os_release_lines)
    assert result == ('void', 'none_detected', 'none_detected'), result
    return True


def main():
    tests = [
        test_installer_arch_group_has_detector_counterparts,
        test_cachyos_without_version,
        test_endeavouros_with_id_like_without_version,
        test_artix_without_version_fields_out_of_order,
        test_manjaro_version_id_is_used,
        test_distro_outside_group_without_version,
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
