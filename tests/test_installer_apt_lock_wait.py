#!/usr/bin/env python3
"""
tests/test_installer_apt_lock_wait.py

Checks that the installer's 'apt-get install' asks for a limited wait when another program holds
the package lock: the command that the installer runs on Ubuntu, Debian and ALT Linux carries
apt's own 'DPkg::Lock::Timeout' option, before the package names.

No package manager is run: 'subprocess.run' of the installer module is a recorder.

'setup_toshy.py' is imported as a module the same way 'tests/test_installer_gtk4_packages.py'
does it: the environment, print(), sys.path and sys.prefix are put back right after the import.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261228'

import os
import sys
import types
import builtins

from unittest import mock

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


PKG_LIST = ['git', 'libinput-tools', 'python3-dev']


def _apt_command_on(distro_id):
    """The command that the installer's APT step runs on this distro, as a list."""
    commands = []

    def record(cmd, **kwargs):
        commands.append((list(cmd), kwargs))
        return types.SimpleNamespace(returncode=0)

    replaced = dict(
        env_ctx=installer.env_ctx.replace(DISTRO_ID=distro_id, DESKTOP_ENV='gnome'),
        cnfg=types.SimpleNamespace(priv_elev_cmd='sudo', pkgs_for_distro=list(PKG_LIST)),
        native_pkg_installer=installer.NativePackageInstaller(),
        call_attn_to_pwd_prompt_if_needed=lambda: None,
        subprocess=types.SimpleNamespace(
            run=record, CalledProcessError=installer.subprocess.CalledProcessError),
        shutil=types.SimpleNamespace(which=lambda name: f'/usr/bin/{name}'),
        print=lambda *args, **kwargs: None)
    quirks = installer.DistroQuirksHandler
    with mock.patch.multiple(installer, create=True, **replaced), \
            mock.patch.object(quirks, 'deb_pkg_exists_in_repos', lambda pkg_name: False):
        installer.PackageInstallDispatcher.install_on_apt_distro()
    assert len(commands) == 1, commands
    command, kwargs = commands[0]
    # apt-get reports the wait itself, so its output has to reach the terminal
    assert not {'stdout', 'stderr', 'capture_output'} & set(kwargs), kwargs
    return command


def test_apt_get_waits_a_limited_time_for_the_lock():
    for distro_id in ['ubuntu', 'debian', 'altlinux']:
        command = _apt_command_on(distro_id)
        assert command[:4] == ['sudo', 'apt-get', 'install', '-y'], (distro_id, command)
        assert command[-len(PKG_LIST):] == PKG_LIST, (distro_id, command)
        options = command[4:-len(PKG_LIST)]
        assert options == ['-o', 'DPkg::Lock::Timeout=300'], (distro_id, options)
    return True


def main():
    tests = [
        test_apt_get_waits_a_limited_time_for_the_lock,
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
