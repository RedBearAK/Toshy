#!/usr/bin/env python3
"""
tests/test_steamos_install_route.py

Checks the installer's SteamOS route: SteamOS ('ID=steamos', 'ID_LIKE=arch' in its os-release)
is detected as 'steamos' and counted as a distro with its own install path (not the pacman
route); 'install' on SteamOS stops with the guidance before its first question, 'prep-only'
before its first elevation, and both go on when the distro is overridden.

The environment detector ('toshy_common/env_context.py') gets os-release lines with its
release file reader patched, so the host's release files are never read. The install sequence
runs with the real environment step over a patched detection, and its questions and first
elevation replaced; print(), error(), warn() and safe_shutdown() are replaced by recorders.

'setup_toshy.py' is imported as 'tests/test_omarchy_distro_id.py' does it: the logger is
stubbed first, and the environment, print(), sys.path and sys.prefix are put back right after.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261222'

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


# As in the guest of Valve's image after the update to the stable branch
STEAMOS_OS_RELEASE = [
    'NAME="SteamOS"',
    'PRETTY_NAME="SteamOS"',
    'VERSION_CODENAME=holo',
    'ID=steamos',
    'ID_LIKE=arch',
    'ANSI_COLOR="1;35"',
    'HOME_URL="https://www.steampowered.com/"',
    'VARIANT_ID=steamdeck',
    'VERSION_ID=3.9.10',
    'BUILD_ID=20261217.1',
]

# Quoted ID, fields in another order, no VERSION_ID
STEAMOS_QUOTED_OS_RELEASE = [
    'ID_LIKE="arch"',
    'BUILD_ID=20260707.10',
    'ID="steamos"',
    'NAME="SteamOS"',
]

# An Arch sibling for contrast: still the pacman route
CACHYOS_OS_RELEASE = [
    'NAME="CachyOS Linux"',
    'ID=cachyos',
    'BUILD_ID=rolling',
]

# No ID line at all
NO_ID_OS_RELEASE = [
    'NAME="SteamOS"',
    'ID_LIKE=arch',
]


_MISSING = object()


class _FreshSettings:
    """A fresh InstallerSettings as the installer's 'cnfg' (which exists only while the
    installer's main sequence runs) while active; the old state is put back afterwards."""

    def __enter__(self):
        self.saved = getattr(installer, 'cnfg', _MISSING)
        installer.cnfg = installer.InstallerSettings()
        return installer.cnfg

    def __exit__(self, *exc_info):
        if self.saved is _MISSING:
            del installer.cnfg
        else:
            installer.cnfg = self.saved
        return False


class _ShutdownCalled(Exception):
    """Raised by the safe_shutdown() stand-in instead of leaving the process."""


class _AdminQuestionReached(Exception):
    """Raised by the ask_admin_capability() stand-in: the sequence got to its first question."""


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
    for group, distros in installer.distro_groups_map.items():
        if distro_id in distros:
            return group
    return None


def _installer_dispatch_method(distro_id):
    for distro_list, installer_method in installer.PackageManagerGroups().dispatch_map.items():
        if distro_id in distro_list:
            return installer_method
    return None


class _Recorders:
    """Replace print(), error(), warn() and safe_shutdown() of the installer while active."""

    def __init__(self):
        self.printed = []
        self.errors = []
        self.warnings = []
        self.shutdown_codes = []

    def __enter__(self):
        self.saved = (installer.error, installer.warn, installer.safe_shutdown, builtins.print,
                        installer.call_attn_to_pwd_prompt_if_needed, installer.print)

        def _record_shutdown(exit_code):
            self.shutdown_codes.append(exit_code)
            raise _ShutdownCalled()

        installer.error = lambda message='', *args, **kwargs: self.errors.append(str(message))
        installer.warn = lambda message='', *args, **kwargs: self.warnings.append(str(message))
        installer.safe_shutdown = _record_shutdown
        installer.call_attn_to_pwd_prompt_if_needed = lambda: None
        # The installer's own print() (a module-level wrapper) and the built-in one
        builtins.print = lambda *args, **kwargs: self.printed.append(
            ' '.join(str(arg) for arg in args))
        installer.print = builtins.print
        return self

    def __exit__(self, *exc_info):
        (installer.error, installer.warn, installer.safe_shutdown, builtins.print,
            installer.call_attn_to_pwd_prompt_if_needed, installer.print) = self.saved
        return False

    def all_text(self):
        return '\n'.join(self.printed + self.errors + self.warnings)


def test_steamos_is_detected_with_its_version():
    assert _detected_id_and_version(STEAMOS_OS_RELEASE) == ('steamos', '3.9.10')
    distro_id, _distro_ver = _detected_id_and_version(STEAMOS_QUOTED_OS_RELEASE)
    assert distro_id == 'steamos', distro_id
    return True


def test_steamos_has_its_own_install_path_not_pacman():
    assert 'steamos' in installer.get_supported_distro_ids_lst()
    assert _installer_package_group('steamos') == 'steamos-based'
    assert 'steamos' not in installer.distro_groups_map['arch-based']
    assert 'steamos' in installer.distros_with_own_install_path_lst
    assert _installer_dispatch_method('steamos') is None
    # No real package list, only the sentinel that fails loudly if it is ever used
    assert installer.pkg_groups_map['steamos-based'] == [
        'STEAMOS-PKGS-COME-FROM-NIX-FLAKE-SEE-nix-README']
    # The Arch sibling keeps the pacman route
    cachyos_id, _cachyos_ver = _detected_id_and_version(CACHYOS_OS_RELEASE)
    assert _installer_dispatch_method(cachyos_id) is \
        installer.PackageInstallDispatcher.install_on_pacman_distro
    # No ID line: the detector falls back on the name, which gives the same route
    no_id, _no_id_ver = _detected_id_and_version(NO_ID_OS_RELEASE)
    assert no_id == 'steamos', no_id
    return True


class _ElevationReached(Exception):
    """Raised by the elevate_privileges() stand-in: the sequence got to its first sudo."""


def _run_install_sequence(detected_id, override_distro=None, prep_only=False):
    """Run run_install_sequence() with the real get_environment_info(), whose detection
    (detect_environment()) reports 'detected_id', and '--override-distro' and '--prep-only'
    as given. A normal run stops at its first question (the admin question); a prep-only run
    answers its questions and stops at its first elevation. Returns the recorders, which way
    it ended, and the questions asked."""
    with _FreshSettings() as settings:
        settings.override_distro = override_distro
        settings.prep_only = prep_only
        return _run_install_sequence_in_settings(detected_id, prep_only)


def _run_install_sequence_in_settings(detected_id, prep_only):
    patched_names = ('env_ctx', 'detect_environment', 'ask_admin_capability',
                        'ask_is_distro_updated', 'elevate_privileges')
    saved = {name: getattr(installer, name) for name in patched_names}
    saved_environ = dict(os.environ)
    questions = []
    detected_ctx = installer.env_ctx.replace(DISTRO_ID=detected_id, DISTRO_VER='3.9.10')

    def _ask_admin():
        questions.append('admin')
        if not prep_only:
            raise _AdminQuestionReached()

    def _ask_updated():
        questions.append('updated')

    def _elevate(*args, **kwargs):
        raise _ElevationReached()

    installer.detect_environment = lambda: detected_ctx
    installer.ask_admin_capability = _ask_admin
    installer.ask_is_distro_updated = _ask_updated
    installer.elevate_privileges = _elevate
    ended = None
    try:
        with _Recorders() as recorders:
            try:
                installer.run_install_sequence(installer.cnfg)
            except _ShutdownCalled:
                ended = 'shutdown'
            except _AdminQuestionReached:
                ended = 'admin question'
            except _ElevationReached:
                ended = 'elevation'
    finally:
        for name, value in saved.items():
            setattr(installer, name, value)
        os.environ.clear()
        os.environ.update(saved_environ)
    return recorders, ended, questions


def _assert_steamos_guidance(recorders):
    assert recorders.shutdown_codes == [1], recorders.shutdown_codes
    text = recorders.all_text()
    assert 'does not apply on SteamOS' in text, text
    assert 'Nothing was changed' in text, text
    assert os.path.join('nix', 'steamos-scaffold.sh') in text, text
    assert 'nix-install' in text, text
    assert "'passwd'" in text, text
    assert 'read-only system stays' in text, text
    assert '"SteamOS" section' in text, text


def test_install_on_steamos_stops_with_guidance_before_any_question():
    recorders, ended, questions = _run_install_sequence('steamos')
    assert ended == 'shutdown', (ended, recorders.all_text())
    assert questions == [], questions
    _assert_steamos_guidance(recorders)
    # Detected once, at the start
    assert recorders.all_text().count('Getting environment information') == 1
    return True


def test_prep_only_on_steamos_stops_with_guidance_before_elevation():
    # Ended by the guidance, so before elevate_privileges() (whose stand-in ends it otherwise)
    recorders, ended, questions = _run_install_sequence('steamos', prep_only=True)
    assert ended == 'shutdown', (ended, recorders.all_text())
    _assert_steamos_guidance(recorders)
    assert questions == ['admin', 'updated'], questions
    return True


def test_install_with_distro_overridden_goes_on_to_its_questions():
    # '--override-distro=arch' on SteamOS: detection says 'steamos', the override in
    # get_environment_info() replaces it, and the sequence goes on to its first question
    # as on any Arch system.
    for override_text in ('arch', 'Arch'):
        recorders, ended, questions = _run_install_sequence('steamos',
                                                            override_distro=override_text)
        assert ended == 'admin question', (ended, recorders.all_text())
        assert questions == ['admin'], questions
        assert 'SteamOS' not in recorders.all_text()
    # Overriding to 'steamos' on another distro gets the guidance
    recorders, ended, _questions = _run_install_sequence('arch', override_distro='steamos')
    assert ended == 'shutdown', (ended, recorders.all_text())
    _assert_steamos_guidance(recorders)
    # A prep-only run with the override goes on to its elevation
    recorders, ended, _questions = _run_install_sequence('steamos', override_distro='arch',
                                                         prep_only=True)
    assert ended == 'elevation', (ended, recorders.all_text())
    return True


def main():
    tests = [
        test_steamos_is_detected_with_its_version,
        test_steamos_has_its_own_install_path_not_pacman,
        test_install_on_steamos_stops_with_guidance_before_any_question,
        test_prep_only_on_steamos_stops_with_guidance_before_elevation,
        test_install_with_distro_overridden_goes_on_to_its_questions,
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
