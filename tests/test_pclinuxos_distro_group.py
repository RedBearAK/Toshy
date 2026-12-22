#!/usr/bin/env python3
"""
tests/test_pclinuxos_distro_group.py

Checks the installer's handling of PCLinuxOS ('ID=pclinuxos', 'ID_LIKE="mandriva"' in its
os-release, SysVinit, dnf 5):

- the environment detector gives the ID 'pclinuxos' and the version '2027', and the installer
  takes it through its own 'pclinuxos-based' group (not 'mandriva-based'), with the group's
  package list unchanged by build_distro_pkg_list() on a system without systemctl, and to the
  dnf dispatch method;
- install_on_dnf_distro() calls its PCLinuxOS sub-method, which runs 'dnf install -y' with the
  privilege command and that list (the package installer is a recorder: nothing is installed);
- configure_uinput_preload() names 'uinput' in a file of its own in the modprobe.preload folder
  that PCLinuxOS's '/etc/rc.modules' reads at boot, leaves a file that names it already and the
  folder's other files alone, does nothing for a missing folder, and says so when the write fails.

The os-release lines are fed to the detector with its release file reader patched, so the host's
release files are never read. The preload folder is a scratch folder, and the privilege command
is a stand-in script in the scratch folder that records its arguments and runs them as the user
(or fails, when told to).

'setup_toshy.py' is imported as a module the same way 'tests/test_omarchy_distro_id.py' does it.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261222'

import os
import sys
import json
import types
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

from toshy_common.env_context import EnvironmentInfo


# '/etc/os-release' of the PCLinuxOS 2026.12 Xfce install (after its first upgrade)
PCLINUXOS_OS_RELEASE = [
    'NAME="PCLinuxOS"',
    'VERSION="2027"',
    'ID=pclinuxos',
    'VERSION_ID=2027',
    'ID_LIKE="mandriva"',
    'PRETTY_NAME="PCLinuxOS 2027"',
    'ANSI_COLOR="1;37"',
    'HOME_URL="http://www.pclinuxos.com/"',
    'SUPPORT_URL="http://www.pclinuxos.com/"',
]

# The same system with the ID quoted, the fields in another order and an older version
PCLINUXOS_QUOTED_OS_RELEASE = [
    'ID_LIKE="mandriva"',
    'VERSION_ID="2026.06"',
    'NAME="PCLinuxOS"',
    'ID="pclinuxos"',
]

# An ID the installer does not know, with 'ID_LIKE="mandriva"': no fallback to 'ID_LIKE'.
UNKNOWN_MANDRIVA_LIKE_OS_RELEASE = [
    'NAME="Quillwort Linux"',
    'ID=quillwort',
    'ID_LIKE="mandriva fedora"',
    'VERSION_ID=7',
]

STANDIN_SUDO = """#!/bin/sh
# Stand-in privilege command: record the arguments as one JSON line, then run them as the user,
# or fail without running them when the folder holds 'fail-tee' and the command is 'tee'.
{python} -I -c 'import json, sys; print(json.dumps(sys.argv[1:]))' "$@" >> '{log}'
if [ "$1" = "tee" ] && [ -e '{fail_marker}' ]; then
    echo "stand-in: refusing to write" >&2
    exit 1
fi
exec "$@"
"""


def _detected(os_release_lines):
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
    return detector.DISTRO_ID, detector.DISTRO_VER, detector.distro_mjr_ver


def _group_of(distro_id):
    """The package list group install_distro_pkgs() picks for 'distro_id', or None."""
    for group, distros in installer.distro_groups_map.items():
        if distro_id in distros:
            return group
    return None


def _dispatch_method_of(distro_id):
    """The package manager method PackageManagerGroups dispatches 'distro_id' to, or None."""
    for distro_list, installer_method in installer.PackageManagerGroups().dispatch_map.items():
        if distro_id in distro_list:
            return installer_method
    return None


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


def _built_pkg_list(distro_id, mjr_ver):
    """build_distro_pkg_list() for the PCLinuxOS group, as on a system without systemctl."""
    with _Patched(env_ctx=installer.env_ctx.replace(DISTRO_ID=distro_id, distro_mjr_ver=mjr_ver),
                    cnfg=types.SimpleNamespace(systemctl_present=False)):
        return installer.build_distro_pkg_list('pclinuxos-based', report=lambda *args: None)


def _assert_pclinuxos_route(os_release_lines, expected_ver, expected_mjr):
    distro_id, distro_ver, mjr_ver = _detected(os_release_lines)
    assert (distro_id, distro_ver, mjr_ver) == ('pclinuxos', expected_ver, expected_mjr), (
        distro_id, distro_ver, mjr_ver)
    assert distro_id in installer.get_supported_distro_ids_lst(), distro_id
    assert _group_of(distro_id) == 'pclinuxos-based', _group_of(distro_id)
    assert distro_id not in installer.distro_groups_map['mandriva-based']
    method = _dispatch_method_of(distro_id)
    assert method is installer.PackageInstallDispatcher.install_on_dnf_distro, method
    built = _built_pkg_list(distro_id, mjr_ver)
    assert built == installer.pkg_groups_map['pclinuxos-based'], built
    # Names that exist only in other distros' repos must not appear
    for foreign_name in ('evtest', 'python3-devel', 'python3-tkinter', 'lib64python-devel',
                            'tkinter', 'gobject-introspection-devel', 'lib64systemd-devel'):
        assert foreign_name not in built, foreign_name


def test_pclinuxos_takes_its_own_dnf_route():
    _assert_pclinuxos_route(PCLINUXOS_OS_RELEASE, '2027', '2027')
    return True


def test_pclinuxos_with_quoted_id_takes_its_own_dnf_route():
    _assert_pclinuxos_route(PCLINUXOS_QUOTED_OS_RELEASE, '2026.06', '2026')
    return True


def test_unknown_mandriva_like_id_is_not_dispatched():
    distro_id, _distro_ver, _mjr_ver = _detected(UNKNOWN_MANDRIVA_LIKE_OS_RELEASE)
    assert distro_id == 'quillwort', distro_id
    assert distro_id not in installer.get_supported_distro_ids_lst(), distro_id
    assert _group_of(distro_id) is None
    assert _dispatch_method_of(distro_id) is None
    return True


def test_dnf_dispatch_runs_dnf_install_with_the_pclinuxos_list():
    recorded = []
    printed = []
    pkg_list = list(installer.pkg_groups_map['pclinuxos-based'])
    fake_installer = types.SimpleNamespace(
        install_pkg_list=lambda cmd_lst, pkg_lst: recorded.append((list(cmd_lst), list(pkg_lst))))
    with _Patched(env_ctx=installer.env_ctx.replace(DISTRO_ID='pclinuxos', distro_mjr_ver='2027'),
                    cnfg=types.SimpleNamespace(priv_elev_cmd='sudo', pkgs_for_distro=pkg_list),
                    native_pkg_installer=fake_installer,
                    call_attn_to_pwd_prompt_if_needed=lambda: None,
                    print=lambda *args, **kwargs: printed.append(' '.join(map(str, args)))):
        installer.PackageInstallDispatcher.install_on_dnf_distro()
    assert recorded == [(['sudo', 'dnf', 'install', '-y'], pkg_list)], recorded
    assert any('install_on_pclinuxos_based' in line for line in printed), printed
    return True


class _PreloadScene:
    """A scratch modprobe.preload folder (or none) and a stand-in privilege command."""
    def __init__(self, make_folder=True, existing_text=None, fail_tee=False):
        self.scratch = tempfile.mkdtemp(prefix='toshy-pclinuxos-preload-test-')
        self.preload_dir = os.path.join(self.scratch, 'modprobe.preload.d')
        self.conf_path = os.path.join(self.preload_dir, 'uinput')
        self.log_path = os.path.join(self.scratch, 'sudo-calls.log')
        fail_marker = os.path.join(self.scratch, 'fail-tee')
        if make_folder:
            os.makedirs(self.preload_dir)
            # Files of other packages, which must be left as they are
            self.others = {'10-fuse.conf': 'fuse\n', '20-snd_seq.conf': 'snd_seq\n',
                            '00-mylivecd': '#\n'}
            for name, text in self.others.items():
                with open(os.path.join(self.preload_dir, name), 'w') as other_file:
                    other_file.write(text)
            if existing_text is not None:
                with open(self.conf_path, 'w') as conf_file:
                    conf_file.write(existing_text)
        else:
            self.others = {}
        if fail_tee:
            open(fail_marker, 'w').close()
        self.sudo_path = os.path.join(self.scratch, 'sudo')
        with open(self.sudo_path, 'w') as sudo_file:
            sudo_file.write(STANDIN_SUDO.format(python=sys.executable, log=self.log_path,
                                                fail_marker=fail_marker))
        os.chmod(self.sudo_path, 0o755)
        open(self.log_path, 'w').close()
        self.messages = []

    def run(self):
        def record(prefix):
            return lambda *args, **kwargs: self.messages.append(
                prefix + ' '.join(str(arg) for arg in args))
        with _Patched(cnfg=types.SimpleNamespace(priv_elev_cmd=self.sudo_path),
                        call_attn_to_pwd_prompt_if_needed=lambda: None,
                        print=record(''), error=record('ERR: ')):
            return installer.configure_uinput_preload(self.preload_dir)

    def calls(self):
        with open(self.log_path) as log_file:
            return [[word.replace(self.preload_dir, '<preload>') for word in json.loads(line)]
                    for line in log_file if line.strip()]

    def content(self):
        try:
            with open(self.conf_path) as conf_file:
                return conf_file.read()
        except FileNotFoundError:
            return None

    def others_untouched(self):
        for name, text in self.others.items():
            with open(os.path.join(self.preload_dir, name)) as other_file:
                if other_file.read() != text:
                    return False
        return True

    def close(self):
        shutil.rmtree(self.scratch)


CHECK_CALL = ['grep', '-q', '-x', 'uinput', '<preload>/uinput']
WRITE_CALL = ['tee', '<preload>/uinput']


def test_preload_file_is_written_when_missing():
    scene = _PreloadScene()
    try:
        assert scene.run() is True
        assert scene.content() == 'uinput\n', scene.content()
        assert scene.calls() == [CHECK_CALL, WRITE_CALL], scene.calls()
        assert scene.others_untouched()
        assert any('Configured uinput for modprobe.preload' in msg for msg in scene.messages), (
            scene.messages)
        # A second run finds it and writes nothing
        assert scene.run() is True
        assert scene.calls() == [CHECK_CALL, WRITE_CALL, CHECK_CALL], scene.calls()
        assert scene.content() == 'uinput\n', scene.content()
    finally:
        scene.close()
    return True


def test_preload_file_naming_uinput_already_is_left_alone():
    existing_text = '# added by hand\nevdev\nuinput\nsnd_seq\n'
    scene = _PreloadScene(existing_text=existing_text)
    try:
        assert scene.run() is True
        assert scene.content() == existing_text, scene.content()
        assert scene.calls() == [CHECK_CALL], scene.calls()
        assert scene.others_untouched()
    finally:
        scene.close()
    return True


def test_missing_preload_folder_does_nothing():
    scene = _PreloadScene(make_folder=False)
    try:
        assert scene.run() is False
        assert scene.calls() == [], scene.calls()
        assert not os.path.exists(scene.preload_dir)
        assert scene.messages == [], scene.messages
    finally:
        scene.close()
    return True


def test_failed_preload_write_is_reported():
    scene = _PreloadScene(fail_tee=True)
    try:
        assert scene.run() is False
        assert scene.calls() == [CHECK_CALL, WRITE_CALL], scene.calls()
        assert scene.content() is None, scene.content()
        assert scene.others_untouched()
        assert any(msg.startswith("ERR: Failed to write '") for msg in scene.messages), (
            scene.messages)
    finally:
        scene.close()
    return True


def main():
    tests = [
        test_pclinuxos_takes_its_own_dnf_route,
        test_pclinuxos_with_quoted_id_takes_its_own_dnf_route,
        test_unknown_mandriva_like_id_is_not_dispatched,
        test_dnf_dispatch_runs_dnf_install_with_the_pclinuxos_list,
        test_preload_file_is_written_when_missing,
        test_preload_file_naming_uinput_already_is_left_alone,
        test_missing_preload_folder_does_nothing,
        test_failed_preload_write_is_reported,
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
