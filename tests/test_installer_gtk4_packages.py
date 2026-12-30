#!/usr/bin/env python3
"""
tests/test_installer_gtk4_packages.py

Tests for the native packages that bring the GTK-4 and libadwaita typelibs, which the
preferences app needs, in 'setup_toshy.py':

- the package lists of the three openSUSE groups hold both typelib packages, on Leap 15.x and
  Leap 16 after the Leap quirks handler too;
- on RHEL 9 the quirks handler adds 'gtk4' and 'libadwaita' only when 'dnf' knows them, and on
  RHEL 8 it does not ask for them;
- on Mageia, OpenMandriva and PCLinuxOS 'dnf install' gets the typelibs as what packages provide,
  each with its version and as one argument, since the names of the packages differ between releases;
- the lists that 'rpm -q' is asked about hold no such entry.

No package manager is run: 'subprocess.run' of the installer module is a recorder.

'setup_toshy.py' is imported as a module the same way 'tests/test_installer_leap_version.py'
does it: the environment, print(), sys.path and sys.prefix are put back right after the import.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261229'

import os
import sys
import types
import builtins

sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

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


SUSE_TYPELIB_PKGS = ['typelib-1_0-Adw-1', 'typelib-1_0-Gtk-4_0']
RHEL_GTK4_PKGS = ['gtk4', 'libadwaita']

_ABSENT = object()


class _Patched:
    """Set installer globals for the length of a 'with' block and put them back after it
    ('cnfg' exists only once main() runs, and 'print' is the built-in: those are removed again)."""
    def __init__(self, **values):
        self.values = values
        self.saved = {}

    def __enter__(self):
        for name, value in self.values.items():
            self.saved[name] = installer.__dict__.get(name, _ABSENT)
            setattr(installer, name, value)
        return self

    def __exit__(self, *exc_info):
        for name, value in self.saved.items():
            if value is _ABSENT:
                delattr(installer, name)
            else:
                setattr(installer, name, value)
        return False


def _quiet(*args, **kwargs):
    pass


########################################################################################
# openSUSE: the typelib packages are in the lists

def test_opensuse_lists_hold_both_typelibs():
    for group in ['tumbleweed-based', 'microos-based', 'leap-based']:
        for pkg in SUSE_TYPELIB_PKGS:
            assert installer.pkg_groups_map[group].count(pkg) == 1, (group, pkg)
    return True


def test_leap_quirks_keep_both_typelibs():
    for mjr_ver in ['15', '16', '17']:
        fake_env = types.SimpleNamespace(DISTRO_ID='opensuse-leap', distro_mjr_ver=mjr_ver)
        fake_cnfg = types.SimpleNamespace(
            pkgs_for_distro=list(installer.pkg_groups_map['leap-based']))
        with _Patched(env_ctx=fake_env, cnfg=fake_cnfg, print=_quiet):
            installer.DistroQuirksHandler.handle_quirks_Leap()
        for pkg in SUSE_TYPELIB_PKGS:
            assert pkg in fake_cnfg.pkgs_for_distro, (mjr_ver, pkg)
    return True


########################################################################################
# RHEL 8 and 9: only what 'dnf' knows is added

def _run_rhel_quirks(distro_id, mjr_ver, known_pkgs):
    """The package list after the RHEL 8/9 quirks handler, and the names it asked 'dnf list'
    about, when 'dnf' knows only 'known_pkgs'."""
    asked = []

    def fake_run(cmd_lst, **kwargs):
        if 'list' not in cmd_lst:
            return types.SimpleNamespace(returncode=0)
        assert cmd_lst[:2] == ['sudo', 'dnf'], cmd_lst
        asked.append(cmd_lst[-1])
        return types.SimpleNamespace(returncode=0 if cmd_lst[-1] in known_pkgs else 1)

    fake_subprocess = types.SimpleNamespace(
        run=fake_run, CalledProcessError=installer.subprocess.CalledProcessError)
    fake_shutil = types.SimpleNamespace(which=lambda cmd: f'/usr/bin/{cmd}')
    fake_env = types.SimpleNamespace(DISTRO_ID=distro_id, distro_mjr_ver=mjr_ver)
    fake_cnfg = types.SimpleNamespace(
        priv_elev_cmd='sudo', pkgs_for_distro=list(installer.pkg_groups_map['rhel-based']))
    with _Patched(env_ctx=fake_env, cnfg=fake_cnfg, subprocess=fake_subprocess,
                    shutil=fake_shutil, is_dnf_repo_enabled=lambda repo_name: True, print=_quiet):
        installer.DistroQuirksHandler.handle_quirks_RHEL_8_and_9()
    return fake_cnfg.pkgs_for_distro, asked


def test_rhel_9_adds_only_available_gtk4_packages():
    cases = [
        ('almalinux', ['gtk4', 'libadwaita', 'zenity']),    # 9.4 and later
        ('rocky', ['zenity', 'gtk4']),                      # 9.0 to 9.3
        ('centos', []),                                     # 'dnf' answers with an error
        ('rhel', ['libadwaita']),
    ]
    for distro_id, known_pkgs in cases:
        pkg_list, asked = _run_rhel_quirks(distro_id, '9', known_pkgs)
        assert asked == RHEL_GTK4_PKGS, (distro_id, asked)
        added = [pkg for pkg in pkg_list if pkg in RHEL_GTK4_PKGS]
        assert added == [pkg for pkg in RHEL_GTK4_PKGS if pkg in known_pkgs], (distro_id, added)
        assert 'zenity' in pkg_list and 'libappindicator-gtk3' in pkg_list, pkg_list
    return True


def test_rhel_8_does_not_get_gtk4_packages():
    for distro_id in ['almalinux', 'centos', 'rhel']:
        pkg_list, asked = _run_rhel_quirks(distro_id, '8', RHEL_GTK4_PKGS)
        assert asked == [], (distro_id, asked)
        assert not [pkg for pkg in pkg_list if pkg in RHEL_GTK4_PKGS], (distro_id, pkg_list)
    return True


########################################################################################
# Mageia, OpenMandriva, PCLinuxOS: the typelibs as what packages provide

PROVIDED_TYPELIBS = ['typelib(Adw) = 1', 'typelib(AyatanaAppIndicator3) = 0.1', 'typelib(Gtk) = 4.0']


def test_typelibs_reach_dnf_as_one_argument_each():
    cases = [
        ('mageia-based', 'mageia', '9'),
        ('mageia-based', 'mageia', '11'),
        ('mandriva-based', 'openmandriva', '26'),
        ('pclinuxos-based', 'pclinuxos', '2027'),
    ]
    for group, distro_id, mjr_ver in cases:
        commands = []
        fake_subprocess = types.SimpleNamespace(
            run=lambda cmd_lst, **kwargs: commands.append(cmd_lst),
            CalledProcessError=installer.subprocess.CalledProcessError)
        fake_env = installer.env_ctx.replace(DISTRO_ID=distro_id, distro_mjr_ver=mjr_ver)
        fake_cnfg = types.SimpleNamespace(priv_elev_cmd='sudo', systemctl_present=True)
        with _Patched(env_ctx=fake_env, cnfg=fake_cnfg, subprocess=fake_subprocess,
                        native_pkg_installer=installer.NativePackageInstaller(),
                        shutil=types.SimpleNamespace(which=lambda cmd: f'/usr/bin/{cmd}'),
                        call_attn_to_pwd_prompt_if_needed=_quiet, print=_quiet):
            fake_cnfg.pkgs_for_distro = installer.build_distro_pkg_list(group, _quiet)
            installer.PackageInstallDispatcher.install_on_dnf_distro()
        assert len(commands) == 1 and commands[0][:4] == ['sudo', 'dnf', 'install', '-y'], commands
        typelibs = [word for word in commands[0] if 'typelib' in word]
        assert typelibs == PROVIDED_TYPELIBS, (distro_id, mjr_ver, typelibs)
        # The package names have a library version in them, and stop 'dnf' where they differ
        assert not [word for word in commands[0] if 'adwaita' in word or 'gtk-gir' in word], commands[0]
    return True


def test_lists_checked_with_rpm_q_hold_package_names_only():
    for group in ['microos-based', 'fedora-immutables']:
        pkg_list = installer.pkg_groups_map[group]
        assert not [pkg for pkg in pkg_list if '(' in pkg or '=' in pkg], (group, pkg_list)
    return True


def main():
    tests = [
        test_opensuse_lists_hold_both_typelibs,
        test_leap_quirks_keep_both_typelibs,
        test_rhel_9_adds_only_available_gtk4_packages,
        test_rhel_8_does_not_get_gtk4_packages,
        test_typelibs_reach_dnf_as_one_argument_each,
        test_lists_checked_with_rpm_q_hold_package_names_only,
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
