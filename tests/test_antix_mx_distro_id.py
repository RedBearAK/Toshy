#!/usr/bin/env python3
"""
tests/test_antix_mx_distro_id.py

Checks that the environment detector gives antiX the distro ID 'antix' and MX Linux the ID
'mxlinux'. Both ship Debian's own '/etc/os-release' ('ID=debian', 'VERSION_ID="13"') and name
themselves only in '/etc/lsb-release' ('DISTRIB_ID=antiX', 'DISTRIB_ID=MX'), which the detector
now uses to replace 'debian', and only 'debian'.

Each case feeds release file lines to the detector ('toshy_common/env_context.py') with its
release file reader patched, so the host's files are never read, and then puts the detected ID
through the installer's own decisions: the supported-ID check, the package list group, the
package list that build_distro_pkg_list() makes from it, the package manager dispatch map, and
the Debian quirks handler's 'kwin-addons' branch on KDE. An install on MX Linux, which worked as
'debian', must get the same package list and route as Debian.

'setup_toshy.py' is imported as a module the same way 'tests/test_omarchy_distro_id.py' does it.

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


# '/etc/os-release' of the MX Linux 25.3 VM (antiX 26.1 has the same lines, with
# 'DEBIAN_VERSION_FULL=13.7')
TRIXIE_OS_RELEASE = [
    'PRETTY_NAME="Debian GNU/Linux 13 (trixie)"',
    'NAME="Debian GNU/Linux"',
    'VERSION_ID="13"',
    'VERSION="13 (trixie)"',
    'VERSION_CODENAME=trixie',
    'DEBIAN_VERSION_FULL=13.8',
    'ID=debian',
    'HOME_URL="https://www.debian.org/"',
    'SUPPORT_URL="https://www.debian.org/support"',
    'BUG_REPORT_URL="https://bugs.debian.org/"',
]

MX_LSB_RELEASE = [
    'PRETTY_NAME="MX 25.3 Infinity"',
    'DISTRIB_ID=MX',
    'DISTRIB_RELEASE=25.3',
    'DISTRIB_CODENAME="Infinity"',
    'DISTRIB_DESCRIPTION="MX 25.3 Infinity"',
]

ANTIX_LSB_RELEASE = [
    'PRETTY_NAME="antiX 26.1 Stephen Kapos"',
    'DISTRIB_ID=antiX',
    'DISTRIB_RELEASE=26.1',
    'DISTRIB_CODENAME="Stephen Kapos"',
    'DISTRIB_DESCRIPTION="antiX 26.1 Stephen Kapos"',
]

# Single quotes, spaces around '=' and the value, a comment, a blank line, and DISTRIB_ID last
ANTIX_ODD_LSB_RELEASE = [
    '# written by hand',
    "DISTRIB_DESCRIPTION='antiX 26.1'",
    '',
    "  DISTRIB_RELEASE = '26.1'",
    "DISTRIB_ID = 'ANTIX' ",
]

MX_DOUBLE_QUOTED_LSB_RELEASE = [
    'DISTRIB_RELEASE="25.3"',
    'DISTRIB_ID="mx"',
]

# Names that are not antiX or MX: each must leave 'debian' as it is
UNRELATED_LSB_RELEASES = {
    'Ubuntu':           ['DISTRIB_ID=Ubuntu', 'DISTRIB_RELEASE=24.04'],
    'MX-like word':     ['DISTRIB_ID=MXtreme', 'DISTRIB_RELEASE=1'],
    'antiX respin':     ['DISTRIB_ID="antiX-respin"'],
    'empty':            ['DISTRIB_ID=', 'DISTRIB_DESCRIPTION="MX 25.3"'],
    'one quote':        ['DISTRIB_ID="MX'],
    'other key':        ['DISTRIB_IDX=MX', 'MY_DISTRIB_ID=antiX'],
}

UBUNTU_OS_RELEASE = [
    'PRETTY_NAME="Ubuntu 24.04.3 LTS"',
    'NAME="Ubuntu"',
    'VERSION_ID="24.04"',
    'ID=ubuntu',
    'ID_LIKE=debian',
]

DEVUAN_OS_RELEASE = [
    'PRETTY_NAME="Devuan GNU/Linux 6 (excalibur)"',
    'NAME="Devuan GNU/Linux"',
    'VERSION_ID="6"',
    'ID=devuan',
    'ID_LIKE=debian',
]


def _detect(os_release_lines, lsb_release_lines=None):
    """The detector's (DISTRO_ID, DISTRO_VER) for these release file lines."""
    original_reader = EnvironmentInfo.__dict__['read_release_files']
    EnvironmentInfo.read_release_files = lambda self: {}
    try:
        detector = EnvironmentInfo()
    finally:
        EnvironmentInfo.read_release_files = original_reader
    detector.release_files = {'/etc/os-release': list(os_release_lines)}
    if lsb_release_lines is not None:
        detector.release_files['/etc/lsb-release'] = list(lsb_release_lines)
    detector._get_distro_name()
    detector._get_distro_id()
    detector._get_distro_version()
    return detector.DISTRO_ID, detector.DISTRO_VER


def _package_group(distro_id):
    for group, distros in installer.distro_groups_map.items():
        if distro_id in distros:
            return group
    return None


def _dispatch_method(distro_id):
    for distro_list, installer_method in installer.PackageManagerGroups().dispatch_map.items():
        if distro_id in distro_list:
            return installer_method
    return None


_MISSING = object()


def _with_installer_settings(run_fn):
    """Run 'run_fn(settings)' with a fresh InstallerSettings as the installer's 'cnfg' (which
    exists only while the installer's main sequence runs), and put the old state back."""
    saved_cnfg = getattr(installer, 'cnfg', _MISSING)
    installer.cnfg = installer.InstallerSettings()
    try:
        return run_fn(installer.cnfg)
    finally:
        if saved_cnfg is _MISSING:
            del installer.cnfg
        else:
            installer.cnfg = saved_cnfg


def _package_list(distro_id, distro_ver, systemctl_present):
    """build_distro_pkg_list() for the group of 'distro_id', as the installer would build it."""
    def _build(settings):
        settings.systemctl_present = systemctl_present
        return installer.build_distro_pkg_list(_package_group(distro_id), report=lambda *a: None)
    saved_env_ctx = installer.env_ctx
    installer.env_ctx = installer.env_ctx.replace(
        DISTRO_ID=distro_id, DISTRO_VER=distro_ver, distro_mjr_ver=distro_ver.split('.')[0])
    try:
        return _with_installer_settings(_build)
    finally:
        installer.env_ctx = saved_env_ctx


def _debian_quirks_packages(distro_id, desktop_env):
    """The packages handle_quirks_Debian() adds for 'distro_id' on 'desktop_env', with the
    'apt-cache' lookup of optional packages replaced (it would ask the host)."""
    handler = installer.DistroQuirksHandler

    def _run_quirks(settings):
        settings.pkgs_for_distro = []
        handler.handle_quirks_Debian()
        return list(settings.pkgs_for_distro)

    saved = (installer.env_ctx, handler.__dict__['add_available_deb_pkgs'], builtins.print)
    installer.env_ctx = installer.env_ctx.replace(
        DISTRO_ID=distro_id, DESKTOP_ENV=desktop_env, DE_MAJ_VER='6')
    handler.add_available_deb_pkgs = staticmethod(lambda pkg_list, description='': None)
    builtins.print = lambda *args, **kwargs: None
    try:
        return _with_installer_settings(_run_quirks)
    finally:
        installer.env_ctx, handler.add_available_deb_pkgs, builtins.print = saved


def _assert_apt_route(distro_id):
    assert distro_id in installer.get_supported_distro_ids_lst(), distro_id
    assert _package_group(distro_id) == 'debian-based', _package_group(distro_id)
    method = _dispatch_method(distro_id)
    assert method is installer.PackageInstallDispatcher.install_on_apt_distro, method


def test_debian_stays_debian():
    assert _detect(TRIXIE_OS_RELEASE) == ('debian', '13')
    assert _detect(TRIXIE_OS_RELEASE, ['DISTRIB_ID=Debian']) == ('debian', '13')
    _assert_apt_route('debian')
    return True


def test_mx_linux_is_mxlinux_with_the_debian_version():
    assert _detect(TRIXIE_OS_RELEASE, MX_LSB_RELEASE) == ('mxlinux', '13')
    assert _detect(TRIXIE_OS_RELEASE, MX_DOUBLE_QUOTED_LSB_RELEASE) == ('mxlinux', '13')
    _assert_apt_route('mxlinux')
    return True


def test_antix_is_antix_with_the_debian_version():
    assert _detect(TRIXIE_OS_RELEASE, ANTIX_LSB_RELEASE) == ('antix', '13')
    assert _detect(TRIXIE_OS_RELEASE, ANTIX_ODD_LSB_RELEASE) == ('antix', '13')
    _assert_apt_route('antix')
    return True


def test_unrelated_distrib_id_on_debian_stays_debian():
    for label, lsb_lines in UNRELATED_LSB_RELEASES.items():
        assert _detect(TRIXIE_OS_RELEASE, lsb_lines) == ('debian', '13'), label
    return True


def test_only_debian_is_overridden():
    assert _detect(UBUNTU_OS_RELEASE, MX_LSB_RELEASE) == ('ubuntu', '24.04')
    assert _detect(DEVUAN_OS_RELEASE, ANTIX_LSB_RELEASE) == ('devuan', '6')
    return True


def test_mx_and_antix_get_the_debian_package_list():
    for systemctl_present in (True, False):
        debian_list = _package_list('debian', '13', systemctl_present)
        assert 'python3-dev' in debian_list and 'zenity' in debian_list, debian_list
        assert ('libsystemd-dev' in debian_list) is systemctl_present, debian_list
        assert _package_list('mxlinux', '13', systemctl_present) == debian_list
        assert _package_list('antix', '13', systemctl_present) == debian_list
    return True


def test_mx_and_antix_keep_the_debian_kde_quirk():
    for distro_id in ('debian', 'mxlinux', 'antix'):
        assert _debian_quirks_packages(distro_id, 'kde') == ['kwin-addons'], distro_id
        assert _debian_quirks_packages(distro_id, 'xfce') == [], distro_id
    # A Debian-based distro with a KDE of its own does not get it
    assert _debian_quirks_packages('kali', 'kde') == []
    return True


def main():
    tests = [
        test_debian_stays_debian,
        test_mx_linux_is_mxlinux_with_the_debian_version,
        test_antix_is_antix_with_the_debian_version,
        test_unrelated_distrib_id_on_debian_stays_debian,
        test_only_debian_is_overridden,
        test_mx_and_antix_get_the_debian_package_list,
        test_mx_and_antix_keep_the_debian_kde_quirk,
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
    return passed == len(tests)


if __name__ == '__main__':
    sys.exit(0 if main() else 1)

# End of file #
