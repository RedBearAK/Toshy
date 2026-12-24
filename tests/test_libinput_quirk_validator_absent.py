#!/usr/bin/env python3
"""
tests/test_libinput_quirk_validator_absent.py

Checks the libinput disable-while-typing quirk step when the command that validates the
quirk file is not there (SteamOS 3.9 ships no 'libinput' command):

  - 'scripts/bin/toshy-libinput.sh install-quirk' writes the entry, says that it could not
    be validated and why, and exits 0, with the 'libinput' command absent and with only its
    'quirks' helper absent; with '--image-based-system' its warning leaves out the package
    install hints. A validation that runs and passes reports success, and one that runs and
    fails still reports the failure and exits non-zero. 'remove-quirk' prints no warning
    about the libinput tools, which it does not use.
  - The installer's step passes '--image-based-system' on SteamOS, openSUSE MicroOS/Aeon and
    a Fedora atomic ID (the systems it already treats as image-based), not on Arch or
    Ubuntu, and reports a failure only when the script exits non-zero.

The script runs from a copy in the test's own folder whose quirks folder points into that
folder, with PATH holding only a folder of links to the ordinary tools it uses plus
stand-ins for 'sudo' (runs the command as the user) and, where a case wants it, 'libinput'.
The real '/etc' and the real 'libinput' are never reached. The installer's subprocess.run
is replaced by a recorder; print() and error() by recorders.

'setup_toshy.py' is imported as 'tests/test_steamos_install_route.py' does it: the logger is
stubbed first, and the environment, print(), sys.path and sys.prefix are put back right after.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261223'

import os
import sys
import types
import shutil
import builtins
import tempfile
import subprocess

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


SCRIPT_PATH = os.path.join(REPO_DIR, 'scripts', 'bin', 'toshy-libinput.sh')
QUIRKS_DIR_LINE = 'QUIRKS_DIR="/etc/libinput"'

# The ordinary tools the script's install and remove paths use, linked into the test's PATH
LINKED_TOOLS = ('bash', 'cat', 'cp', 'grep', 'awk', 'sed', 'mkdir', 'mktemp', 'rm', 'tee',
                'basename', 'tput')

# Lines of the package install hint list
HINT_MARKERS = ('sudo pacman -S libinput-tools', 'sudo apt install libinput-tools',
                'sudo zypper install libinput-tools')

# 'libinput' stand-ins: the 'quirks' helper there and validating, there and finding an
# error, and missing (the dispatcher says so and exits non-zero)
LIBINPUT_VALIDATES = '''#!/bin/sh
if [ "$1" = quirks ] && [ "$2" = --help ]; then echo "Usage: libinput quirks"; exit 0; fi
if [ "$1" = quirks ] && [ "$2" = validate ]; then exit 0; fi
exit 2
'''
LIBINPUT_FINDS_ERROR = '''#!/bin/sh
if [ "$1" = quirks ] && [ "$2" = --help ]; then echo "Usage: libinput quirks"; exit 0; fi
if [ "$1" = quirks ] && [ "$2" = validate ]; then
    echo "local-overrides.quirks: section 3: unknown key 'AttrKeyboardIntegrashun'"
    exit 1
fi
exit 2
'''
LIBINPUT_WITHOUT_QUIRKS = '''#!/bin/sh
echo "libinput: quirks is not installed" >&2
exit 1
'''


class _ScriptPlace:
    """A copy of the script with its quirks folder in a scratch folder, and a PATH of
    linked tools plus stand-ins; 'libinput_text' None leaves 'libinput' out of PATH."""

    def __init__(self, libinput_text=None, existing_quirks=None):
        self.libinput_text = libinput_text
        self.existing_quirks = existing_quirks

    def __enter__(self):
        self.scratch = tempfile.mkdtemp(prefix='toshy-libinput-validator-')
        self.quirks_dir = os.path.join(self.scratch, 'etc-libinput')
        self.quirks_file = os.path.join(self.quirks_dir, 'local-overrides.quirks')
        self.bin_dir = os.path.join(self.scratch, 'bin')
        self.home_dir = os.path.join(self.scratch, 'home')
        os.mkdir(self.bin_dir)
        os.mkdir(self.home_dir)
        with open(SCRIPT_PATH, 'r', encoding='utf-8') as script_file:
            script_text = script_file.read()
        assert script_text.count(QUIRKS_DIR_LINE) == 1, 'the quirks folder line moved'
        self.script_copy = os.path.join(self.scratch, 'toshy-libinput.sh')
        with open(self.script_copy, 'w', encoding='utf-8') as copy_file:
            copy_file.write(script_text.replace(QUIRKS_DIR_LINE,
                                                f'QUIRKS_DIR="{self.quirks_dir}"'))
        for tool_name in LINKED_TOOLS:
            tool_path = shutil.which(tool_name, path='/usr/bin:/bin')
            if tool_path:
                os.symlink(tool_path, os.path.join(self.bin_dir, tool_name))
        self._write_standin('sudo', '#!/bin/sh\n[ "$1" = -k ] && exit 0\nexec "$@"\n')
        if self.libinput_text is not None:
            self._write_standin('libinput', self.libinput_text)
        if self.existing_quirks is not None:
            os.mkdir(self.quirks_dir)
            with open(self.quirks_file, 'w', encoding='utf-8') as quirks_file:
                quirks_file.write(self.existing_quirks)
        return self

    def _write_standin(self, name, text):
        standin_path = os.path.join(self.bin_dir, name)
        with open(standin_path, 'w', encoding='utf-8') as standin_file:
            standin_file.write(text)
        os.chmod(standin_path, 0o755)

    def run(self, *args):
        env = {'PATH': self.bin_dir, 'HOME': self.home_dir, 'TERM': 'dumb', 'LC_ALL': 'C'}
        bash_path = os.path.join(self.bin_dir, 'bash')
        result = subprocess.run([bash_path, self.script_copy, *args], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                universal_newlines=True, timeout=60)
        # Without colour codes, for plain comparisons
        plain_text = result.stdout
        for code in ('\033[0;31m', '\033[0;32m', '\033[0;33m', '\033[0;34m', '\033[0;35m',
                        '\033[0;36m', '\033[1m', '\033[2m', '\033[0m'):
            plain_text = plain_text.replace(code, '')
        return result.returncode, plain_text

    def quirks_text(self):
        try:
            with open(self.quirks_file, 'r', encoding='utf-8') as quirks_file:
                return quirks_file.read()
        except FileNotFoundError:
            return None

    def __exit__(self, *exc_info):
        shutil.rmtree(self.scratch, ignore_errors=True)
        return False


ENTRY_LINES = ['[XWayKeyz Virtual Keyboard]', 'MatchUdevType=keyboard',
                'MatchName=*(virtual) Keyboard', 'AttrKeyboardIntegration=internal']


def _assert_entry_written(place):
    quirks_text = place.quirks_text()
    assert quirks_text is not None, 'no quirks file written'
    for entry_line in ENTRY_LINES:
        assert entry_line in quirks_text.splitlines(), quirks_text


def test_install_without_libinput_writes_and_does_not_fail():
    with _ScriptPlace(libinput_text=None) as place:
        status, output = place.run('install-quirk')
        assert status == 0, (status, output)
        _assert_entry_written(place)
        assert f"✓ DWT quirk entry written to '{place.quirks_file}'." in output, output
        assert ("It could not be validated: the 'libinput' command is not installed."
                in output), output
        assert "The quirk entry can be written without it, but not validated." in output, output
        assert 'validation failed' not in output and '✗' not in output, output
        assert 'ERROR' not in output, output
        # An ordinary distro keeps the install hints
        for hint_marker in HINT_MARKERS:
            assert hint_marker in output, (hint_marker, output)
        assert 'Most operations in this script will not work.' not in output, output
    return True


def test_install_without_libinput_on_an_image_based_system_has_no_hint():
    with _ScriptPlace(libinput_text=None) as place:
        status, output = place.run('install-quirk', '--image-based-system')
        assert status == 0, (status, output)
        _assert_entry_written(place)
        assert ("It could not be validated: the 'libinput' command is not installed."
                in output), output
        for hint_marker in HINT_MARKERS:
            assert hint_marker not in output, (hint_marker, output)
        assert 'pacman' not in output and 'sudo dnf' not in output, output
        assert ('No install hint: on this image-based system the libinput tools may' in output
                and 'be part of the system image, come as a layered package (which may' in output
                and 'need a reboot to appear), or not be available at all. The quirk' in output
                and 'entry works without them; they are needed only to validate it.' in output), output
        assert 'Toshy installer adds where it can' not in output, output
        assert 'not from a package command' not in output, output
    return True


def test_install_without_the_quirks_helper_writes_and_does_not_fail():
    # An existing file with another section: the entry is appended, the other kept
    other_section = '[Some Other Device]\nMatchName=Other Device Name\nAttrKeyboardIntegration=external\n'
    with _ScriptPlace(libinput_text=LIBINPUT_WITHOUT_QUIRKS, existing_quirks=other_section) as place:
        status, output = place.run('install-quirk', '--image-based-system')
        assert status == 0, (status, output)
        _assert_entry_written(place)
        assert '[Some Other Device]' in place.quirks_text(), place.quirks_text()
        assert ("It could not be validated: the 'libinput quirks' helper is not installed."
                in output), output
        assert 'validation failed' not in output, output
        for hint_marker in HINT_MARKERS:
            assert hint_marker not in output, (hint_marker, output)
    return True


def test_install_with_libinput_validating_reports_success():
    with _ScriptPlace(libinput_text=LIBINPUT_VALIDATES) as place:
        status, output = place.run('install-quirk')
        assert status == 0, (status, output)
        _assert_entry_written(place)
        assert '✓ DWT quirk entry installed and validated successfully.' in output, output
        assert 'WARNING' not in output and 'could not be validated' not in output, output
    return True


def test_install_with_libinput_finding_an_error_still_fails():
    for extra_args in ((), ('--image-based-system',)):
        with _ScriptPlace(libinput_text=LIBINPUT_FINDS_ERROR) as place:
            status, output = place.run('install-quirk', *extra_args)
            assert status != 0, (extra_args, status, output)
            _assert_entry_written(place)
            assert '✗ Entry written but validation failed:' in output, output
            assert "unknown key 'AttrKeyboardIntegrashun'" in output, output
    return True


def test_remove_quirk_has_no_libinput_warning():
    with _ScriptPlace(libinput_text=None) as place:
        status, output = place.run('install-quirk')
        assert status == 0, (status, output)
        status, output = place.run('remove-quirk')
        assert status == 0, (status, output)
        assert '✓ DWT quirk entry removed.' in output, output
        assert 'WARNING' not in output and 'libinput-tools' not in output, output
        assert place.quirks_text() is None, place.quirks_text()
    return True


def test_unknown_option_is_refused():
    with _ScriptPlace(libinput_text=None) as place:
        status, output = place.run('install-quirk', '--read-only')
        assert status != 0, (status, output)
        assert 'Unknown option: --read-only' in output, output
        assert place.quirks_text() is None, place.quirks_text()
    return True


class _StepRun:
    """Run install_libinput_dwt_quirk() with the distro ID given, subprocess.run replaced by
    a recorder (the check says 'not installed', the install exits with 'install_status'),
    and print() and error() recorded."""

    def __init__(self, distro_id, install_status):
        self.distro_id = distro_id
        self.install_status = install_status
        self.commands = []
        self.printed = []
        self.errors = []

    def __enter__(self):
        self.saved_cnfg = getattr(installer, 'cnfg', None)
        self.saved = (installer.env_ctx, subprocess.run, installer.error, builtins.print,
                        installer.print, installer.is_fedora_atomic)
        installer.cnfg = installer.InstallerSettings()
        installer.cnfg.priv_elev_cmd = 'elevate-standin'
        installer.env_ctx = installer.env_ctx.replace(DISTRO_ID=self.distro_id)
        installer.is_fedora_atomic = lambda: False      # no look at the host's ostree files

        def _fake_run(cmd_lst, **kwargs):
            self.commands.append(list(cmd_lst))
            status = 1 if 'check-quirk' in cmd_lst else self.install_status
            return subprocess.CompletedProcess(cmd_lst, status, '', '')

        subprocess.run = _fake_run
        installer.error = lambda message='', *args, **kwargs: self.errors.append(str(message))
        builtins.print = lambda *args, **kwargs: self.printed.append(
            ' '.join(str(arg) for arg in args))
        installer.print = builtins.print
        return self

    def __exit__(self, *exc_info):
        (installer.env_ctx, subprocess.run, installer.error, builtins.print,
            installer.print, installer.is_fedora_atomic) = self.saved
        if self.saved_cnfg is None:
            del installer.cnfg
        else:
            installer.cnfg = self.saved_cnfg
        return False


def test_installer_passes_the_option_on_image_based_systems_only():
    expected = {'steamos': True, 'opensuse-aeon': True, 'kinoite': True, 'arch': False,
                'ubuntu': False, 'opensuse-tumbleweed': False}
    for distro_id, image_based in expected.items():
        with _StepRun(distro_id, install_status=0) as step:
            installer.install_libinput_dwt_quirk()
        install_cmds = [cmd for cmd in step.commands if 'install-quirk' in cmd]
        assert len(install_cmds) == 1, (distro_id, step.commands)
        assert install_cmds[0][0] == 'elevate-standin', install_cmds
        assert ('--image-based-system' in install_cmds[0]) is image_based, (distro_id, install_cmds)
        assert install_cmds[0].index('install-quirk') == len(install_cmds[0]) - 1 - image_based
        assert step.errors == [], (distro_id, step.errors)
    return True


def test_installer_reports_failure_only_on_a_non_zero_exit():
    with _StepRun('steamos', install_status=0) as step:
        installer.install_libinput_dwt_quirk()
        assert installer.cnfg.dwt_quirk_installed is True
    assert step.errors == [], step.errors
    with _StepRun('steamos', install_status=1) as step:
        installer.install_libinput_dwt_quirk()
        assert not installer.cnfg.dwt_quirk_installed
    assert step.errors == ['Failed to install the libinput DWT quirk.'], step.errors
    return True


def test_image_based_check_uses_the_fedora_atomic_check():
    saved = (installer.env_ctx, installer.is_fedora_atomic)
    try:
        installer.env_ctx = installer.env_ctx.replace(DISTRO_ID='fedora')
        installer.is_fedora_atomic = lambda: True
        assert installer.on_image_based_system() is True
        installer.is_fedora_atomic = lambda: False
        assert installer.on_image_based_system() is False
        installer.env_ctx = installer.env_ctx.replace(DISTRO_ID=None)
        assert installer.on_image_based_system() is False
    finally:
        installer.env_ctx, installer.is_fedora_atomic = saved
    return True


def main():
    tests = [
        test_install_without_libinput_writes_and_does_not_fail,
        test_install_without_libinput_on_an_image_based_system_has_no_hint,
        test_install_without_the_quirks_helper_writes_and_does_not_fail,
        test_install_with_libinput_validating_reports_success,
        test_install_with_libinput_finding_an_error_still_fails,
        test_remove_quirk_has_no_libinput_warning,
        test_unknown_option_is_refused,
        test_installer_passes_the_option_on_image_based_systems_only,
        test_installer_reports_failure_only_on_a_non_zero_exit,
        test_image_based_check_uses_the_fedora_atomic_check,
    ]
    score = 0
    for test_func in tests:
        try:
            if test_func():
                score += 1
                print(f'PASS: {test_func.__name__}')
        except AssertionError as assert_err:
            print(f'FAIL: {test_func.__name__}: {assert_err}')
    print(f'{score}/{len(tests)} passed')
    return 0 if score == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
