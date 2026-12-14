#!/usr/bin/env python3
"""
tests/test_installer_leap_version.py

Tests for the openSUSE Leap pieces of 'setup_toshy.py': is_Leap_16_or_later() compares the
Leap major version as a number and treats a missing or non-numeric version as Leap 15.x, and
the Leap quirks handler swaps the 'python311' names for the 'python3' ones on Leap 16 and
later and leaves the list alone on Leap 15.x.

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


def _leap_env(distro_mjr_ver, distro_id: str = 'opensuse-leap'):
    return types.SimpleNamespace(DISTRO_ID=distro_id, distro_mjr_ver=distro_mjr_ver,
                                    DISTRO_VER=f'{distro_mjr_ver}.0')


########################################################################################
# is_Leap_16_or_later()

def test_leap_version_compared_as_number():
    """Major versions as env_context makes them ('16.0' gives '16'), plus odd shapes."""
    cases = [
        ('15', False),          # Leap 15.6
        ('16', True),           # Leap 16.0
        ('17', True),           # a future 17.1
        ('9', False),           # would sort after '16' as a string
        (None, False),
        ('', False),
        ('none_detected', False),
        ('16 beta', False),     # a value with a space is not a number
        (' 16', True),          # int() strips surrounding spaces
    ]
    for distro_mjr_ver, expected in cases:
        with _Patched(env_ctx=_leap_env(distro_mjr_ver)):
            got = installer.is_Leap_16_or_later()
        assert got is expected, (distro_mjr_ver, got)
    return True


def test_not_leap_is_never_leap_16():
    """Tumbleweed and MicroOS have date versions far above 16; they are not Leap."""
    for distro_id in ['opensuse-tumbleweed', 'opensuse-microos', 'fedora']:
        with _Patched(env_ctx=_leap_env('20261201', distro_id)):
            assert installer.is_Leap_16_or_later() is False, distro_id
    return True


########################################################################################
# Leap quirks handler: the python311 -> python3 swap

def _run_leap_quirks(distro_mjr_ver) -> 'list[str]':
    leap_list = list(installer.pkg_groups_map['leap-based'])
    fake_cnfg = types.SimpleNamespace(pkgs_for_distro=leap_list)
    with _Patched(env_ctx=_leap_env(distro_mjr_ver), cnfg=fake_cnfg,
                    print=lambda *args, **kwargs: None):
        installer.DistroQuirksHandler.handle_quirks_Leap()
    return fake_cnfg.pkgs_for_distro


def test_leap_16_gets_python3_names():
    original = installer.pkg_groups_map['leap-based']
    swapped = _run_leap_quirks('16')
    assert not [pkg for pkg in swapped if pkg.startswith('python311')], swapped
    for pkg in ['python3', 'python3-dbus-python-devel', 'python3-devel', 'python3-tk']:
        assert pkg in swapped, (pkg, swapped)
    # Everything else stays, in the same order, and the list keeps its length
    assert len(swapped) == len(original), swapped
    others_before = [pkg for pkg in original if not pkg.startswith('python311')]
    others_after = [pkg for pkg in swapped if not pkg.startswith('python3')]
    assert others_before == others_after, (others_before, others_after)
    return True


def test_leap_17_also_gets_python3_names():
    swapped = _run_leap_quirks('17')
    assert 'python3-devel' in swapped and 'python311-devel' not in swapped, swapped
    return True


def test_leap_15_keeps_python311_names():
    for distro_mjr_ver in ['15', 'none_detected']:
        kept = _run_leap_quirks(distro_mjr_ver)
        assert kept == installer.pkg_groups_map['leap-based'], (distro_mjr_ver, kept)
    return True


def main():
    tests = [
        test_leap_version_compared_as_number,
        test_not_leap_is_never_leap_16,
        test_leap_16_gets_python3_names,
        test_leap_17_also_gets_python3_names,
        test_leap_15_keeps_python311_names,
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
