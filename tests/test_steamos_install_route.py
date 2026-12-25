#!/usr/bin/env python3
"""
tests/test_steamos_install_route.py

Checks the installer's SteamOS route: SteamOS ('ID=steamos', 'ID_LIKE=arch' in its os-release)
is detected as 'steamos' and counted as a distro with its own install path (not the pacman
route); 'install' on SteamOS stops with the guidance before its first question, 'prep-only'
before its first elevation, and both go on when the distro is overridden; the keep list
'nix-install' writes on SteamOS holds the Toshy files in '/etc', is not written elsewhere, and
a failed write is reported without stopping; uninstall removes that file and nothing else
there on SteamOS, and leaves the folder alone elsewhere.

The environment detector ('toshy_common/env_context.py') gets os-release lines with its
release file reader patched, so the host's release files are never read. The install sequence
runs with the real environment step over a patched detection, and its questions and first
elevation replaced. The keep list steps run with the keep list path pointed into the test's
own folder and with a stand-in elevation command from that folder that runs the given
command as the user (no sudo). The password attention step, print(), error(), warn() and
safe_shutdown() are replaced by recorders.

'setup_toshy.py' is imported as 'tests/test_omarchy_distro_id.py' does it: the logger is
stubbed first, and the environment, print(), sys.path and sys.prefix are put back right after.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261223'

import os
import sys
import stat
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
    assert recorders.shutdown_codes == [installer.stopped_with_guidance_status], (
        recorders.shutdown_codes)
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


def _make_elevation_standin(folder):
    """A stand-in for sudo in 'folder': runs the given command as the user."""
    standin_path = os.path.join(folder, 'elevate-standin')
    with open(standin_path, 'w') as standin_file:
        standin_file.write('#!/bin/sh\nexec "$@"\n')
    os.chmod(standin_path, 0o755)
    return standin_path


class _KeepListPlace:
    """Point the keep list path into a scratch folder, set the elevation stand-in and the
    distro ID, and put them all back afterwards."""

    def __init__(self, distro_id, sub_path=('etc', 'atomic-update.conf.d', 'toshy.conf')):
        self.distro_id = distro_id
        self.sub_path = sub_path

    def __enter__(self):
        self.scratch = tempfile.mkdtemp(prefix='toshy-steamos-keep-')
        self.keep_path = os.path.join(self.scratch, *self.sub_path)
        self.settings = _FreshSettings()
        self.settings.__enter__()
        self.saved = (installer.steamos_keep_list_path, installer.env_ctx)
        installer.steamos_keep_list_path = self.keep_path
        installer.cnfg.priv_elev_cmd = _make_elevation_standin(self.scratch)
        installer.env_ctx = installer.env_ctx.replace(DISTRO_ID=self.distro_id)
        return self

    def __exit__(self, *exc_info):
        installer.steamos_keep_list_path, installer.env_ctx = self.saved
        self.settings.__exit__(*exc_info)
        for root, dirs, _files in os.walk(self.scratch):
            for dir_name in dirs:
                os.chmod(os.path.join(root, dir_name), 0o700)
        shutil.rmtree(self.scratch, ignore_errors=True)
        return False


def test_keep_list_names_the_files_nix_install_writes():
    assert installer.steamos_kept_files == [
        '/etc/udev/rules.d/70-toshy-keymapper-input.rules',
        '/etc/modules-load.d/uinput.conf',
        '/etc/libinput/local-overrides.quirks',
    ]
    # The same paths the steps use (udev rules, uinput module file, libinput quirk)
    with open(os.path.join(REPO_DIR, 'scripts', 'bin', 'toshy-libinput.sh')) as script_file:
        script_text = script_file.read()
    assert 'QUIRKS_DIR="/etc/libinput"' in script_text
    assert 'QUIRKS_FILE="${QUIRKS_DIR}/local-overrides.quirks"' in script_text
    assert installer.udev_rules_dir == '/etc/udev/rules.d'
    keep_lines = [line for line in installer.steamos_keep_list_text().splitlines()
                    if line and not line.startswith('#')]
    assert keep_lines == installer.steamos_kept_files, keep_lines
    return True


def test_keep_list_written_on_steamos_and_left_alone_when_in_place():
    with _KeepListPlace('steamos') as place, _Recorders() as recorders:
        assert installer.install_steamos_keep_list() is True
        with open(place.keep_path) as keep_file:
            assert keep_file.read() == installer.steamos_keep_list_text()
        assert any('Wrote' in line for line in recorders.printed), recorders.printed
        # A second run finds it in place and does not write again
        os.chmod(place.keep_path, 0o444)
        os.chmod(os.path.dirname(place.keep_path), 0o555)
        assert installer.install_steamos_keep_list() is True
        assert any('already in place' in line for line in recorders.printed), recorders.printed
        assert recorders.errors == [] and recorders.warnings == [], recorders.all_text()
    return True


def test_keep_list_with_other_content_is_replaced():
    with _KeepListPlace('steamos') as place, _Recorders() as recorders:
        os.makedirs(os.path.dirname(place.keep_path))
        with open(place.keep_path, 'w') as keep_file:
            keep_file.write('/etc/udev/rules.d/70-toshy-keymapper-input.rules\n')
        assert installer.install_steamos_keep_list() is True
        with open(place.keep_path) as keep_file:
            assert keep_file.read() == installer.steamos_keep_list_text()
        assert recorders.warnings == [], recorders.warnings
    return True


def test_keep_list_not_written_on_other_distros():
    for distro_id in ('arch', 'nixos', 'fedora'):
        with _KeepListPlace(distro_id) as place, _Recorders() as recorders:
            assert installer.install_steamos_keep_list() is False
            assert not os.path.exists(os.path.dirname(place.keep_path)), distro_id
            assert recorders.printed == [], recorders.printed
    return True


def test_keep_list_write_failure_is_reported_and_install_goes_on():
    with _KeepListPlace('steamos', sub_path=('etc', 'atomic-update.conf.d', 'toshy.conf')) \
            as place, _Recorders() as recorders:
        etc_dir = os.path.join(place.scratch, 'etc')
        os.makedirs(etc_dir)
        os.chmod(etc_dir, stat.S_IRUSR | stat.S_IXUSR)       # the folder cannot be made
        assert installer.install_steamos_keep_list() is False
        assert recorders.shutdown_codes == [], recorders.shutdown_codes
        assert not os.path.exists(place.keep_path)
        assert any('Could not write the keep list' in line for line in recorders.errors), \
            recorders.errors
        assert any('not in place' in line and 'nix-install' in line
                    for line in recorders.warnings), recorders.warnings
    return True


def _fill_keep_folder(keep_path):
    """The keep list folder with Toshy's list and two other files, as SteamOS has it.
    Returns the other files' paths and texts."""
    keep_dir = os.path.dirname(keep_path)
    os.makedirs(keep_dir, exist_ok=True)
    with open(keep_path, 'w') as keep_file:
        keep_file.write(installer.steamos_keep_list_text())
    others = {}
    for name, text in (('example-additional-keep-list.conf', '# from Valve\n'),
                        ('zz-mine.conf', '/etc/my-file\n/etc/other-file\n'),
                        ('toshy.conf.bak', 'a backup of 7 lines, not ours to remove\n')):
        other_path = os.path.join(keep_dir, name)
        with open(other_path, 'w') as other_file:
            other_file.write(text)
        others[other_path] = text
    return others


def test_uninstall_removes_only_the_keep_list_on_steamos():
    with _KeepListPlace('steamos') as place, _Recorders() as recorders:
        others = _fill_keep_folder(place.keep_path)
        installer.remove_steamos_keep_list()
        assert not os.path.exists(place.keep_path)
        assert os.path.isdir(os.path.dirname(place.keep_path))
        for other_path, text in others.items():
            with open(other_path) as other_file:
                assert other_file.read() == text, other_path
        assert recorders.errors == [], recorders.errors
        # Already gone: still no error
        installer.remove_steamos_keep_list()
        assert recorders.errors == [], recorders.errors
    return True


def test_uninstall_elsewhere_leaves_the_keep_folder_alone():
    for distro_id in ('arch', 'fedora', 'nixos'):
        with _KeepListPlace(distro_id) as place, _Recorders() as recorders:
            others = _fill_keep_folder(place.keep_path)
            installer.remove_steamos_keep_list()
            assert os.path.exists(place.keep_path), distro_id
            for other_path, text in others.items():
                with open(other_path) as other_file:
                    assert other_file.read() == text, other_path
            assert recorders.errors == [] and recorders.printed == [], recorders.all_text()
    return True


def test_uninstall_keep_list_removal_failure_is_reported():
    with _KeepListPlace('steamos') as place, _Recorders() as recorders:
        _fill_keep_folder(place.keep_path)
        os.chmod(os.path.dirname(place.keep_path), stat.S_IRUSR | stat.S_IXUSR)
        installer.remove_steamos_keep_list()
        assert os.path.exists(place.keep_path)
        assert any('Problem removing the Toshy keep list' in line for line in recorders.errors), \
            recorders.errors
    return True


def test_uninstall_keep_list_lines():
    """One line when the keep list goes with the rules file, one when it stays with it; none
    on other distros, and none when there is no keep list to keep."""
    with _KeepListPlace('steamos') as place, _Recorders() as recorders:
        _fill_keep_folder(place.keep_path)
        installer.remove_steamos_keep_list()
        assert recorders.printed == [f"Removed the SteamOS keep list '{place.keep_path}' with "
                                        "the rules file."], recorders.printed
    with _KeepListPlace('steamos') as place, _Recorders() as recorders:
        _fill_keep_folder(place.keep_path)
        installer.report_steamos_keep_list_kept()
        assert recorders.printed == [f"Kept the SteamOS keep list '{place.keep_path}', with the "
                                        "rules file it keeps across updates."], recorders.printed
        assert os.path.exists(place.keep_path)
    with _KeepListPlace('steamos') as place, _Recorders() as recorders:
        installer.report_steamos_keep_list_kept()
        installer.remove_steamos_keep_list()
        assert recorders.printed == [], recorders.printed
    with _KeepListPlace('arch') as place, _Recorders() as recorders:
        _fill_keep_folder(place.keep_path)
        installer.report_steamos_keep_list_kept()
        assert recorders.printed == [], recorders.printed
    return True


COSMIC_NOTE_STANDIN = 'COSMIC-NOTE-STANDIN'
SEPARATOR_LINE = '=' * 80


def _closing_lines(distro_id, link_state, keep_list_present=False):
    """The lines print_uninstall_closing() prints for 'distro_id', with runtime_link_state()
    giving 'link_state', no skipped task and a stand-in COSMIC note, and the keep list in
    the test's own folder (present or not)."""
    link_path = '/stand/in/home/.local/state/toshy/runtime'
    with _KeepListPlace(distro_id) as place, _Recorders() as recorders:
        if keep_list_present:
            _fill_keep_folder(place.keep_path)
        installer.cnfg.separator = SEPARATOR_LINE
        # The rules folder, the home and the group answer: none of the desktop leftovers
        # and no rules file (the host's own are never looked at)
        leftover_home = os.path.join(place.scratch, 'home')
        os.makedirs(leftover_home)
        patched = {'runtime_link_state': lambda: (link_path, link_state),
                    'skipped_tasks_since': lambda count: [],
                    'print_cosmic_compose_backup_note': lambda: print(COSMIC_NOTE_STANDIN),
                    'udev_rules_dir': os.path.join(place.scratch, 'rules.d'),
                    'home_dir': leftover_home,
                    'user_in_group_on_host': lambda group_name, user_name: False}
        saved = {name: getattr(installer, name) for name in patched}
        try:
            for name, value in patched.items():
                setattr(installer, name, value)
            installer.print_uninstall_closing(0)
        finally:
            for name, value in saved.items():
                setattr(installer, name, value)
        return list(recorders.printed), place.keep_path, link_path


# What the uninstall's closing printed before this change (base 'setup_toshy.py'), for the
# same stand-ins
BASE_CLOSING_LINES = [
    '', '', SEPARATOR_LINE,
    'Toshy uninstall complete. Reboot if indicated above with ASCII banner.',
    "The '~/.config/toshy' folder with your settings has NOT been removed.",
    COSMIC_NOTE_STANDIN,
    'Please report any problems or leftover files/commands on the GitHub repo:',
    '  https://github.com/RedBearAK/toshy/issues/',
    SEPARATOR_LINE, '',
]


def test_uninstall_closing_unchanged_for_an_ordinary_install():
    for distro_id in ('arch', 'fedora', 'ubuntu'):
        printed, _keep_path, _link_path = _closing_lines(distro_id, 'absent')
        assert printed == BASE_CLOSING_LINES, (distro_id, printed)
    return True


def test_uninstall_leftovers_with_a_runtime_link_elsewhere():
    for link_state in ('valid', 'broken'):
        printed, _keep_path, link_path = _closing_lines('arch', link_state)
        text = ' '.join('\n'.join(printed).split())     # wrapped lines read as one
        assert 'Not removed by this uninstall (nothing below was run for you):' in text, text
        assert "home-manager/flake.nix':" in text, text
        assert "home-manager/home.nix' if you added one there" in text, text
        assert "the 'toshy' input" in text and "'services.toshy.enable'" in text, text
        # 'home-manager switch' fails when the input is gone and this argument is still there
        assert "the word 'toshy' in the arguments of 'outputs'" in text, text
        assert '        home-manager switch' in printed, printed
        assert f"runtime link '{link_path}'" in text, text
        assert '        nix-collect-garbage -d' in printed, printed
        assert "Nix installer's own uninstall procedure" in text, text
        assert 'rm -rf' not in text and '/etc/' not in text, text
        assert all(len(line) <= 80 for printed_text in printed
                    for line in printed_text.split('\n') if '/' not in line), printed
        # The block sits after the config folder line, before the COSMIC note
        assert (printed.index("The '~/.config/toshy' folder with your settings has NOT been "
                                "removed.") < printed.index('        home-manager switch')
                < printed.index(COSMIC_NOTE_STANDIN)), printed
    return True


def test_uninstall_leftovers_on_steamos():
    printed, keep_path, _link_path = _closing_lines('steamos', 'absent', keep_list_present=True)
    text = ' '.join('\n'.join(printed).split())     # wrapped lines read as one
    assert '        home-manager switch' in printed and '        nix-collect-garbage -d' in printed
    assert 'runtime link' not in text, text
    assert "'/etc/modules-load.d/uinput.conf'" in text, text
    assert "'/etc/libinput/local-overrides.quirks'" in text, text
    assert any(line.startswith("        bash '") and line.endswith("toshy-libinput.sh' remove-quirk")
                for line in printed), printed
    assert "        sudo rm '/etc/modules-load.d/uinput.conf'" in printed, printed
    assert f"        sudo rm '{keep_path}'" in printed, printed
    assert 'rm -rf' not in text, text
    printed, keep_path, _link_path = _closing_lines('steamos', 'valid', keep_list_present=False)
    text = ' '.join('\n'.join(printed).split())
    assert 'runtime link' in text, text
    assert 'No keep list names them now, so the next SteamOS update removes them.' in text, text
    assert f"sudo rm '{keep_path}'" not in text, text
    return True


def test_uninstall_calls_the_removal_with_the_udev_rules():
    import inspect
    body = inspect.getsource(installer.uninstall_toshy)
    rules_at = body.index("if response_rm_udev_rules.lower() == 'y':\n        # define the udev")
    removal_at = body.index('remove_steamos_keep_list()')
    reload_at = body.index('reload_udev_rules()', rules_at)
    assert rules_at < removal_at < reload_at, (rules_at, removal_at, reload_at)
    assert body.count('remove_steamos_keep_list()') == 1
    return True


def test_nix_install_sequence_calls_the_keep_list_after_the_system_steps():
    source_text = installer.run_nix_install_sequence.__code__.co_names
    assert 'install_steamos_keep_list' in source_text
    import inspect
    body = inspect.getsource(installer.run_nix_install_sequence)
    assert body.index('verify_user_groups()') < body.index('install_steamos_keep_list()') \
        < body.index('install_user_files_steps()')
    return True


def main():
    tests = [
        test_steamos_is_detected_with_its_version,
        test_steamos_has_its_own_install_path_not_pacman,
        test_install_on_steamos_stops_with_guidance_before_any_question,
        test_prep_only_on_steamos_stops_with_guidance_before_elevation,
        test_install_with_distro_overridden_goes_on_to_its_questions,
        test_keep_list_names_the_files_nix_install_writes,
        test_keep_list_written_on_steamos_and_left_alone_when_in_place,
        test_keep_list_with_other_content_is_replaced,
        test_keep_list_not_written_on_other_distros,
        test_keep_list_write_failure_is_reported_and_install_goes_on,
        test_uninstall_removes_only_the_keep_list_on_steamos,
        test_uninstall_elsewhere_leaves_the_keep_folder_alone,
        test_uninstall_keep_list_removal_failure_is_reported,
        test_uninstall_keep_list_lines,
        test_uninstall_closing_unchanged_for_an_ordinary_install,
        test_uninstall_leftovers_with_a_runtime_link_elsewhere,
        test_uninstall_leftovers_on_steamos,
        test_uninstall_calls_the_removal_with_the_udev_rules,
        test_nix_install_sequence_calls_the_keep_list_after_the_system_steps,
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
