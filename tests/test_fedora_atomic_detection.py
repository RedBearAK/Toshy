#!/usr/bin/env python3
"""
tests/test_fedora_atomic_detection.py

Tests for how 'setup_toshy.py' finds Fedora atomic systems: fedora_atomic_check() over
os-release values, the '/run/ostree-booted' marker and the commands on PATH; the native
package step (package list and package manager) following its decision; and the early
refusal, before the GNOME extension step, when the package manager it would use is missing.

Fedora Atomic desktops keep 'ID=fedora' in os-release (Silverblue 45 in a VM printed
DISTRO_ID 'fedora', VARIANT_ID 'silverblue'), so the distro ID alone sent them to 'dnf',
which they do not have.

No real system state is read: the marker is a file in a private folder (or a path that does
not exist), and PATH points at a private folder of stand-in commands ('rpm-ostree', 'dnf',
'rpm'), so shutil.which() and subprocess find only those.

'setup_toshy.py' is imported as a module the same way 'tests/test_installer_leap_version.py'
does it: the logger is stubbed first, and the environment, print(), sys.path and sys.prefix
are put back right after the import.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261220'

import os
import ast
import sys
import types
import time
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


class _Host:
    """A private folder with the ostree marker (or not) and a folder of stand-in commands,
    put on PATH for the duration of a 'with' block. A command written 'dnf->dnf5' is a
    symlink to the stand-in 'dnf5' (Fedora's 'dnf' is such a link). The stand-in 'rpm'
    answers 'rpm -q' with "installed" for the packages in 'installed' only. A command named
    in 'scripts' runs that shell text first (a stand-in 'rpm-ostree status --json')."""

    def __init__(self, ostree_booted: 'bool', commands: 'list[str]',
                    installed: 'list[str]' = (), scripts: 'dict[str, str]' = None):
        self.scratch = tempfile.mkdtemp(prefix='toshy-fedora-atomic-test-')
        self.marker_path = os.path.join(self.scratch, 'run', 'ostree-booted')
        if ostree_booted:
            os.makedirs(os.path.dirname(self.marker_path))
            with open(self.marker_path, 'w') as marker_file:
                marker_file.write('')
        self.tool_dir = os.path.join(self.scratch, 'bin')
        os.makedirs(self.tool_dir)
        for command in commands:
            command, _, link_target = command.partition('->')
            tool_path = os.path.join(self.tool_dir, command)
            if link_target:
                os.symlink(link_target, tool_path)
                continue
            with open(tool_path, 'w') as tool_file:
                tool_file.write('#!/bin/sh\n')
                if scripts and command in scripts:
                    tool_file.write(scripts[command])
                if command == 'rpm' and installed:
                    tool_file.write(f'case "$2" in {"|".join(installed)}) exit 0 ;; esac\n')
                # 'rpm -q' answers "not installed" for every other package
                tool_file.write('exit 1\n')
            os.chmod(tool_path, 0o755)

    def __enter__(self):
        self.saved_path = os.environ.get('PATH')
        os.environ['PATH'] = self.tool_dir
        return self

    def __exit__(self, *exc_info):
        if self.saved_path is None:
            os.environ.pop('PATH', None)
        else:
            os.environ['PATH'] = self.saved_path
        shutil.rmtree(self.scratch, ignore_errors=True)
        return False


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


def _env(distro_id, variant_id='none_detected', override=None):
    """env_ctx and cnfg the way main() leaves them: an override replaces DISTRO_ID."""
    env_ctx = types.SimpleNamespace(DISTRO_ID=override.casefold() if override else distro_id,
                                    VARIANT_ID=variant_id, distro_mjr_ver='45')
    cnfg = types.SimpleNamespace(override_distro=override, priv_elev_cmd='sudo',
                                    separator='=' * 20, systemctl_present=True,
                                    pkgs_for_distro=[], skip_native=None,
                                    unprivileged_user=None)
    return env_ctx, cnfg


def _check(distro_id, variant_id, ostree_booted, commands, override=None):
    env_ctx, cnfg = _env(distro_id, variant_id, override)
    with _Host(ostree_booted, commands) as host:
        with _Patched(env_ctx=env_ctx, cnfg=cnfg, ostree_booted_path=host.marker_path):
            return installer.fedora_atomic_check()


########################################################################################
# fedora_atomic_check()

RPM_OSTREE = installer.FEDORA_ROUTE_RPM_OSTREE
IMAGE_BUILD = installer.FEDORA_ROUTE_IMAGE_BUILD
DNF = installer.FEDORA_ROUTE_DNF
NOT_FEDORA = installer.FEDORA_ROUTE_NONE

# (label, os-release ID, VARIANT_ID, '/run/ostree-booted' exists, commands on PATH,
#  '--override-distro' value, expected route, text the reason must contain)
PREDICATE_CASES = [
    ('stock Silverblue 45, no dnf', 'fedora', 'silverblue', True, ['rpm-ostree', 'rpm'],
        None, RPM_OSTREE, "VARIANT_ID 'silverblue'"),
    ('stock Kinoite with a dnf', 'fedora', 'kinoite', True, ['rpm-ostree', 'dnf', 'rpm'],
        None, RPM_OSTREE, "'rpm-ostree' is at"),
    ('a variant name in no list', 'fedora', 'cosmic-atomic', True, ['rpm', 'rpm-ostree'],
        None, RPM_OSTREE, "VARIANT_ID 'cosmic-atomic'"),
    ('Fedora CoreOS', 'fedora', 'coreos', True, ['rpm-ostree'],
        None, RPM_OSTREE, 'image-based'),
    ('Bazzite by its own ID, no markers', 'bazzite', 'bazzite-gnome-nvidia', False, [],
        None, RPM_OSTREE, "'bazzite' is in the Fedora atomic list"),
    ('Fedora Workstation with rpm-ostree installed', 'fedora', 'workstation', False,
        ['dnf', 'rpm', 'rpm-ostree'], None, DNF, 'package-based'),
    ('bootc image with dnf, no rpm-ostree', 'fedora', 'none_detected', True,
        ['bootc', 'dnf5', 'dnf->dnf5', 'rpm'], None, IMAGE_BUILD, "'bootc' is at"),
    ('bootc image with rpm-ostree and dnf', 'fedora', 'none_detected', True,
        ['dnf', 'rpm', 'bootc', 'rpm-ostree'], None, RPM_OSTREE, "'rpm-ostree' is at"),
    ('bootc image without dnf or rpm-ostree', 'fedora', 'none_detected', True,
        ['rpm', 'bootc'], None, IMAGE_BUILD, 'only come from its image build'),
    ('ostree without bootc or rpm-ostree', 'fedora', 'iot', True, ['dnf', 'rpm'],
        None, IMAGE_BUILD, "exists and no 'rpm-ostree'"),
    ('Ultramarine bootc image, no rpm-ostree', 'ultramarine', 'flagship', True,
        ['bootc', 'rpm'], None, IMAGE_BUILD, "distro ID 'ultramarine'"),
    ('Nobara booted from ostree', 'nobara', 'none_detected', True, ['rpm-ostree'],
        None, RPM_OSTREE, "distro ID 'nobara'"),
    ('Ultramarine, package-based', 'ultramarine', 'flagship', False, ['dnf'],
        None, DNF, "distro ID 'ultramarine'"),
    ('Endless OS, ostree without rpm-ostree', 'endless', 'none_detected', True, [],
        None, NOT_FEDORA, 'not a Fedora-family ID'),
    ('openSUSE with ostree and rpm-ostree', 'opensuse-tumbleweed', 'none_detected', True,
        ['rpm-ostree', 'zypper'], None, NOT_FEDORA, 'not a Fedora-family ID'),
    ('override to silverblue on Workstation', 'fedora', 'workstation', False, ['dnf'],
        'Silverblue', RPM_OSTREE, "'silverblue' is in the Fedora atomic list"),
    ('override to fedora on Silverblue', 'fedora', 'silverblue', True, ['rpm-ostree'],
        'fedora', DNF, "'--override-distro'"),
    ('override to kinoite on Silverblue', 'fedora', 'silverblue', True, ['rpm-ostree'],
        'kinoite', RPM_OSTREE, "'kinoite' is in the Fedora atomic list"),
    ('override to fedora on a bootc image', 'fedora', 'none_detected', True,
        ['bootc', 'dnf', 'rpm'], 'fedora', DNF, "'--override-distro'"),
    ('override to silverblue on a bootc image', 'fedora', 'none_detected', True,
        ['rpm', 'bootc'], 'silverblue', RPM_OSTREE, "'silverblue' is in the Fedora atomic"),
]


def test_predicate_over_systems():
    for (label, distro_id, variant_id, ostree_booted, commands, override,
            expected, reason_part) in PREDICATE_CASES:
        route, reason = _check(distro_id, variant_id, ostree_booted, commands, override)
        assert route == expected, (label, route, reason)
        assert reason_part in reason, (label, reason)
        assert '\n' not in reason, (label, reason)
        if route == IMAGE_BUILD:
            assert ("'bootc' is at" in reason) == ('bootc' in commands), (label, reason)
    return True


def test_marker_path_named_in_reason():
    """The reason names the marker file as it was looked up."""
    env_ctx, cnfg = _env('fedora', 'sericea')
    with _Host(True, ['rpm-ostree']) as host:
        with _Patched(env_ctx=env_ctx, cnfg=cnfg, ostree_booted_path=host.marker_path):
            route, reason = installer.fedora_atomic_check()
            assert route == RPM_OSTREE, reason
            assert f"'{host.marker_path}' exists" in reason, reason
            assert installer.is_fedora_atomic() is True
    return True


########################################################################################
# install_distro_pkgs(): package list and package manager follow the decision

class _InstallRecorder:
    def __init__(self):
        self.calls = []

    def install_pkg_list(self, cmd_lst, pkg_lst):
        self.calls.append((list(cmd_lst), list(pkg_lst)))

    def show_pkg_install_success_msg(self):
        pass


def _fake_pkg_groups():
    pkg_groups = dict(installer.pkg_groups_map)
    pkg_groups['fedora-based'] = ['list-for-dnf', 'gcc', 'zenity']
    pkg_groups['fedora-immutables'] = ['list-for-rpm-ostree', 'evtest', 'gcc', 'unzip']
    return pkg_groups


def _install(distro_id, variant_id, ostree_booted, commands, override=None, installed=(),
                scripts=None):
    """Run install_distro_pkgs() with a recording package installer. Returns
    (calls to install_pkg_list, printed and error lines, cnfg.pkgs_for_distro, outcome)
    where outcome is 'stopped' when it called safe_shutdown(), else 'returned'."""
    env_ctx, cnfg = _env(distro_id, variant_id, override)
    recorder = _InstallRecorder()
    printed = []
    outcome = 'returned'
    with _Host(ostree_booted, commands, installed, scripts) as host:
        with _Patched(env_ctx=env_ctx, cnfg=cnfg, ostree_booted_path=host.marker_path,
                        native_pkg_installer=recorder, pkg_groups_map=_fake_pkg_groups(),
                        print=lambda *args, **kwargs: printed.append(' '.join(map(str, args))),
                        error=lambda text, *args, **kwargs: printed.append(text),
                        call_attn_to_pwd_prompt_if_needed=lambda: None,
                        show_task_completed_msg=lambda *args, **kwargs: None,
                        safe_shutdown=_raise_exit):
            try:
                installer.install_distro_pkgs()
            except SystemExit:
                outcome = 'stopped'
    return recorder.calls, printed, cnfg.pkgs_for_distro, outcome


def _raise_exit(code):
    raise SystemExit(code)


# (label, ID, VARIANT_ID, marker, commands, override, package manager, list marker)
DISPATCH_CASES = [
    ('stock Silverblue', 'fedora', 'silverblue', True, ['rpm-ostree', 'rpm'], None,
        'rpm-ostree', 'list-for-rpm-ostree'),
    ('Sway Atomic with a dnf', 'fedora', 'sericea', True, ['dnf', 'rpm', 'rpm-ostree'], None,
        'rpm-ostree', 'list-for-rpm-ostree'),
    ('Fedora Workstation', 'fedora', 'workstation', False, ['dnf', 'rpm'], None,
        'dnf', 'list-for-dnf'),
    ('Bazzite by ID', 'bazzite', 'bazzite-deck', False, ['rpm'], None,
        'rpm-ostree', 'list-for-rpm-ostree'),
    ('bootc image with rpm-ostree', 'fedora', 'none_detected', True,
        ['bootc', 'rpm-ostree', 'dnf5', 'dnf->dnf5', 'rpm'], None,
        'rpm-ostree', 'list-for-rpm-ostree'),
    ('override to fedora on Kinoite', 'fedora', 'kinoite', True, ['rpm-ostree', 'rpm'],
        'fedora', 'dnf', 'list-for-dnf'),
    ('override to silverblue on Workstation', 'fedora', 'workstation', False, ['rpm', 'dnf'],
        'silverblue', 'rpm-ostree', 'list-for-rpm-ostree'),
]


def test_dispatch_follows_decision():
    for (label, distro_id, variant_id, ostree_booted, commands, override,
            pkg_mgr, list_marker) in DISPATCH_CASES:
        calls, printed, pkgs, outcome = _install(distro_id, variant_id, ostree_booted,
                                                    commands, override)
        assert outcome == 'returned' and len(calls) == 1, (label, calls, printed)
        cmd_lst, pkg_lst = calls[0]
        assert pkg_mgr in cmd_lst, (label, cmd_lst)
        other_mgr = 'dnf' if pkg_mgr == 'rpm-ostree' else 'rpm-ostree'
        assert other_mgr not in cmd_lst, (label, cmd_lst)
        assert list_marker in pkgs and list_marker in pkg_lst, (label, pkgs, pkg_lst)
        check_lines = [line for line in printed if line.startswith('Fedora atomic check: ')]
        assert len(check_lines) == 1, (label, printed)
    return True


def test_dispatch_names_what_was_seen():
    """The printed line for a stock Silverblue names the variant and the marker."""
    calls, printed, pkgs, outcome = _install('fedora', 'silverblue', True, ['rpm-ostree', 'rpm'])
    check_line = [line for line in printed if line.startswith('Fedora atomic check: ')][0]
    assert "VARIANT_ID 'silverblue'" in check_line, check_line
    assert "ostree-booted' exists" in check_line, check_line
    return True


BOOTC_NOTE_PART = "'bootc upgrade' (and bootc's automatic updates) refuse to run"


def _status_script(json_text, exit_code=0):
    """Shell text for a stand-in 'rpm-ostree' that prints json_text for 'status --json'.
    Shell builtins only: PATH holds just the stand-in commands."""
    assert "'" not in json_text
    return (f"if [ \"$1 $2\" = 'status --json' ]; then\nprintf '%s\\n' '{json_text}'\n"
            f"exit {exit_code}\nfi\n")


# The booted deployment of stock Silverblue 45 installed from its ISO, as 'rpm-ostree status
# --json' printed it there for an ordinary user (trimmed): an ostree ref in 'origin'.
SILVERBLUE_STATUS = """{"deployments": [{"unlocked": "none", "requested-local-packages": [],
  "osname": "fedora", "origin": "fedora:fedora/45/x86_64/silverblue",
  "checksum": "a205a59a6a05aa4b443269d2e92cbba9eb03f62ffd78db18730062eefe10c90b",
  "version": "45.1.4", "requested-packages": [], "staged": false, "booted": true,
  "packages": []}], "transaction": null, "cached-update": null, "update-driver": null}"""

# A system booted from a container image, with an older ostree-ref deployment kept for rollback
# listed first and a staged container deployment that is not booted.
CONTAINER_STATUS = """{"deployments": [
  {"osname": "fedora", "staged": true, "booted": false,
   "container-image-reference": "ostree-image-signed:docker://quay.io/fedora/fedora-bootc:45"},
  {"osname": "fedora", "origin": "fedora:fedora/44/x86_64/silverblue", "booted": false},
  {"osname": "fedora", "staged": false, "booted": true, "requested-packages": [],
   "container-image-reference": "ostree-unverified-registry:quay.io/example/desktop:latest",
   "container-image-reference-digest": "sha256:5e0b"}], "transaction": null}"""

# Booted from an ostree ref, with a container image staged for the next boot (not yet booted).
REBASE_STAGED_STATUS = """{"deployments": [
  {"staged": true, "booted": false,
   "container-image-reference": "ostree-image-signed:docker://quay.io/fedora/fedora-silverblue:45"},
  {"origin": "fedora:fedora/45/x86_64/silverblue", "booted": true, "packages": ["evtest"]}]}"""


def test_rpm_ostree_route_notes_bootc():
    """Layering prints one line about 'bootc upgrade' only where a 'bootc' command exists and
    the booted deployment comes from a container image; a Silverblue that ships 'bootc' but
    boots an ostree ref gets none, and neither does a run with nothing left to layer."""
    for (label, commands, installed, status_json, expect_note) in [
            ('bootc image with rpm-ostree', ['rpm', 'bootc', 'rpm-ostree'], (),
                CONTAINER_STATUS, True),
            ('Silverblue that ships bootc', ['rpm-ostree', 'dnf5', 'bootc', 'rpm'],
                ('gcc', 'evtest'), SILVERBLUE_STATUS, False),
            ('container image staged, ostree ref booted', ['bootc', 'rpm', 'rpm-ostree'],
                ('unzip',), REBASE_STAGED_STATUS, False),
            ('container image without bootc', ['rpm-ostree', 'rpm'], ('zenity',),
                CONTAINER_STATUS, False),
            ('Kinoite without bootc', ['rpm-ostree', 'rpm'], ('evtest',),
                SILVERBLUE_STATUS, False),
            ('bootc image with all packages', ['bootc', 'rpm-ostree', 'rpm'],
                ('list-for-rpm-ostree', 'evtest', 'gcc', 'unzip'), CONTAINER_STATUS, False)]:
        calls, printed, pkgs, outcome = _install(
            'fedora', 'none_detected', True, commands, installed=installed,
            scripts={'rpm-ostree': _status_script(status_json)})
        note_lines = [line for line in printed if BOOTC_NOTE_PART in line]
        assert len(note_lines) == (1 if expect_note else 0), (label, printed)
        if expect_note:
            assert "'rpm-ostree upgrade'" in note_lines[0], note_lines
            assert 'boots from a container image' in note_lines[0], note_lines
            layered = calls[0][1]
            assert set(layered).isdisjoint(installed), (label, layered)
        elif set(pkgs) - set(installed):
            # the note is gone, the layering is not
            assert len(calls) == 1 and 'rpm-ostree' in calls[0][0], (label, calls)
    return True


def test_bootc_note_probe_failures():
    """An 'rpm-ostree status --json' that fails, prints something unreadable, hangs past the
    timeout or lacks the expected keys leaves the note out, and the layering still runs."""
    cases = [
        ('exits non-zero after printing a container status',
            _status_script(CONTAINER_STATUS, exit_code=1)),
        ('prints garbage', "printf 'error: \\377 not json {\\n'\nexit 0\n"),
        ('hangs past the timeout', 'while :; do :; done\n'),     # no 'sleep' on PATH
        ('JSON without deployments', _status_script('{"transaction": null}')),
        ('deployments is not a list', _status_script('{"deployments": {"booted": true}}')),
        ('top level is a list', _status_script('[{"booted": true}]')),
        ('booted deployment without an image key', _status_script(
            '{"deployments": [{"booted": true, "osname": "fedora"}, "stray"]}')),
        ('image reference is null', _status_script(
            '{"deployments": [{"booted": true, "container-image-reference": null}]}')),
        ('booted given as a string', _status_script(
            '{"deployments": [{"booted": "true", '
            '"container-image-reference": "ostree-unverified-registry:quay.io/example/os"}]}')),
    ]
    for label, script in cases:
        started = time.monotonic()
        with _Patched(rpm_ostree_status_timeout_s=1):
            calls, printed, pkgs, outcome = _install(
                'fedora', 'none_detected', True, ['bootc', 'rpm-ostree', 'rpm'],
                installed=('gcc',), scripts={'rpm-ostree': script})
        elapsed = time.monotonic() - started
        assert elapsed < 10, (label, elapsed)
        assert not any(BOOTC_NOTE_PART in line for line in printed), (label, printed)
        assert outcome == 'returned' and len(calls) == 1, (label, calls, printed)
        assert 'rpm-ostree' in calls[0][0] and 'gcc' not in calls[0][1], (label, calls)
    return True


def test_image_build_route_installs_nothing():
    """A bootc image without 'rpm-ostree' never gets a package manager call: with every
    package in the image the step says so and returns; with one missing it stops."""
    for (label, commands, installed, expected) in [
            ('every package in the image', ['bootc', 'dnf5', 'dnf->dnf5', 'rpm'],
                ('unzip', 'list-for-rpm-ostree', 'gcc', 'evtest'), 'returned'),
            ('one package missing', ['rpm', 'bootc', 'dnf'],
                ('evtest', 'list-for-rpm-ostree', 'unzip'), 'stopped'),
            ('nothing in the image, no dnf', ['rpm', 'bootc'], (), 'stopped')]:
        calls, printed, pkgs, outcome = _install('fedora', 'none_detected', True, commands,
                                                    installed=installed)
        assert calls == [], (label, calls)
        assert outcome == expected, (label, outcome, printed)
        if expected == 'returned':
            assert any('Nothing to install' in line for line in printed), (label, printed)
        else:
            assert any('Nothing was changed' in line for line in printed), (label, printed)
    return True


########################################################################################
# refuse_missing_fedora_pkg_mgr(): before the GNOME extension step

def _refuse(distro_id, variant_id, ostree_booted, commands, override=None, installed=(),
                **cnfg_values):
    """Returns ('continued' or 'stopped', error lines, printed lines)."""
    env_ctx, cnfg = _env(distro_id, variant_id, override)
    for name, value in cnfg_values.items():
        setattr(cnfg, name, value)
    errors = []
    printed = []
    with _Host(ostree_booted, commands, installed) as host:
        with _Patched(env_ctx=env_ctx, cnfg=cnfg, ostree_booted_path=host.marker_path,
                        pkg_groups_map=_fake_pkg_groups(),
                        error=lambda text, *args, **kwargs: errors.append(text),
                        print=lambda *args, **kwargs: printed.append(' '.join(map(str, args))),
                        safe_shutdown=_raise_exit):
            try:
                installer.refuse_missing_fedora_pkg_mgr()
                return 'continued', errors, printed
            except SystemExit:
                return 'stopped', errors, printed


def test_early_refusal():
    # (label, ID, VARIANT_ID, marker, commands, override, extra cnfg, outcome, named command)
    cases = [
        ('Silverblue as seen in the VM: no dnf', 'fedora', 'silverblue', True,
            ['rpm-ostree'], None, {}, 'continued', None),
        ('override to fedora on Silverblue', 'fedora', 'silverblue', True,
            ['rpm-ostree'], 'fedora', {}, 'stopped', "'dnf'"),
        ('override to kinoite without rpm-ostree', 'fedora', 'workstation', False,
            ['dnf', 'rpm'], 'kinoite', {}, 'stopped', "'rpm-ostree'"),
        ('Workstation with dnf', 'fedora', 'workstation', False, ['dnf'], None, {},
            'continued', None),
        ('Fedora with nothing, --skip-native', 'fedora', 'workstation', False, [], None,
            {'skip_native': True}, 'continued', None),
        ('Fedora with nothing, unprivileged user', 'fedora', 'workstation', True, [], None,
            {'unprivileged_user': True}, 'continued', None),
        ('Debian is not checked here', 'debian', 'none_detected', False, [], None, {},
            'continued', None),
    ]
    for (label, distro_id, variant_id, ostree_booted, commands, override, cnfg_values,
            expected, named_cmd) in cases:
        outcome, errors, printed = _refuse(distro_id, variant_id, ostree_booted, commands,
                                            override, **cnfg_values)
        assert outcome == expected, (label, outcome, errors)
        if named_cmd:
            assert named_cmd in errors[0], (label, errors)
            assert any(line.startswith('Fedora atomic check: ') for line in errors), errors
    return True


# (label, ID, VARIANT_ID, marker, commands, override, installed packages, extra cnfg,
#  outcome, packages the Containerfile line must list, in order, or None)
IMAGE_BUILD_REFUSAL_CASES = [
    ('bootc image, dnf is a link to dnf5, nothing installed', 'fedora', 'none_detected', True,
        ['bootc', 'dnf5', 'dnf->dnf5', 'rpm'], None, (), {},
        'stopped', ['list-for-rpm-ostree', 'evtest', 'gcc', 'unzip']),
    ('bootc image, two of four installed', 'fedora', 'none_detected', True,
        ['rpm', 'dnf', 'bootc'], None, ('gcc', 'list-for-rpm-ostree'), {},
        'stopped', ['evtest', 'unzip']),
    ('ostree without bootc or dnf, one missing', 'nobara', 'none_detected', True, ['rpm'],
        None, ('unzip', 'evtest', 'list-for-rpm-ostree'), {}, 'stopped', ['gcc']),
    ('bootc image with every package', 'fedora', 'none_detected', True, ['rpm', 'bootc'],
        None, ('evtest', 'unzip', 'gcc', 'list-for-rpm-ostree'), {}, 'continued', None),
    ('bootc image, nothing installed, --skip-native', 'fedora', 'none_detected', True,
        ['bootc'], None, (), {'skip_native': True}, 'continued', None),
    ('bootc image, unprivileged user', 'fedora', 'none_detected', True, ['bootc', 'rpm'],
        None, (), {'unprivileged_user': True}, 'continued', None),
    ('override to fedora on a bootc image with dnf', 'fedora', 'none_detected', True,
        ['dnf', 'bootc', 'rpm'], 'fedora', (), {}, 'continued', None),
]


def test_image_build_refusal():
    """An image-based system without 'rpm-ostree' stops before any change unless its image
    has every package; the message says what the system is, why, the ways forward with the
    missing packages on a Containerfile line, and that nothing was changed."""
    for (label, distro_id, variant_id, ostree_booted, commands, override, installed,
            cnfg_values, expected, listed_pkgs) in IMAGE_BUILD_REFUSAL_CASES:
        outcome, errors, printed = _refuse(distro_id, variant_id, ostree_booted, commands,
                                            override, installed, **cnfg_values)
        assert outcome == expected, (label, outcome, errors)
        if expected == 'continued':
            assert errors == [], (label, errors)
            continue
        text = '\n'.join(errors)
        assert 'image-based' in errors[0] and "without 'rpm-ostree'" in errors[0], errors
        assert 'Fedora atomic check: ' in text, (label, text)
        assert 'temporary overlay that is lost at the next reboot' in text, (label, text)
        assert "'--skip-native'" in text, (label, text)
        assert errors[-1] == 'Nothing was changed.', (label, errors)
        assert ("'bootc' is at" in text) == ('bootc' in commands), (label, text)
        run_lines = [line.strip() for line in printed if 'RUN dnf install' in line]
        assert run_lines == ['RUN dnf install -y ' + ' '.join(listed_pkgs)], (label, printed)
    return True


def test_override_without_rpm_ostree_still_refused():
    """An override to an atomic ID on a bootc image without 'rpm-ostree' is taken as given,
    and the missing 'rpm-ostree' stops the install before any change."""
    outcome, errors, printed = _refuse('fedora', 'none_detected', True, ['bootc', 'rpm', 'dnf'],
                                        'kinoite')
    assert outcome == 'stopped', errors
    assert "'rpm-ostree' not available" in errors[0], errors
    return True


def test_early_refusal_runs_before_extension_step():
    """In run_install_sequence(), the check is called before gnome_extensions_step()."""
    with open(installer.__file__, 'r', encoding='utf-8') as source_file:
        tree = ast.parse(source_file.read())
    sequence = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                and node.name == 'run_install_sequence'][0]
    call_lines = {}
    for node in ast.walk(sequence):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            call_lines.setdefault(node.func.id, []).append(node.lineno)
    assert 'refuse_missing_fedora_pkg_mgr' in call_lines, sorted(call_lines)
    assert 'gnome_extensions_step' in call_lines, sorted(call_lines)
    assert (min(call_lines['refuse_missing_fedora_pkg_mgr'])
            < min(call_lines['gnome_extensions_step'])), call_lines
    return True


########################################################################################
# create_group() asks the same predicate

def test_group_route_follows_decision():
    """On a Fedora atomic system create_group() takes the '/etc/group' copy route even
    when '/usr/lib/group' does not list the group; elsewhere it runs 'groupadd'."""
    for (distro_id, variant_id, ostree_booted, commands, expected_route) in [
            ('fedora', 'onyx', True, ['rpm-ostree'], 'copy'),
            ('fedora', 'workstation', False, ['dnf', 'rpm-ostree'], 'groupadd'),
            ('fedora', 'none_detected', True, ['dnf', 'bootc'], 'copy'),
            ('fedora', 'workstation', False, ['dnf'], 'groupadd'),
            ('bazzite', 'bazzite-gnome', False, [], 'copy')]:
        env_ctx, cnfg = _env(distro_id, variant_id)
        routes = []

        def fake_entry_to_copy(group_name, lib_lists_group):
            routes.append('copy')
            return 'groupadd', None, []

        def fake_run_group_command(cmd_lst, **kwargs):
            routes.append('groupadd' if 'groupadd' in cmd_lst else ' '.join(cmd_lst))

        with _Host(ostree_booted, commands) as host:
            with _Patched(env_ctx=env_ctx, cnfg=cnfg, ostree_booted_path=host.marker_path,
                            group_exists_in_etc_group=lambda name: False,
                            group_exists_in_usr_lib_group=lambda name: False,
                            entry_to_copy=fake_entry_to_copy,
                            run_group_command=fake_run_group_command,
                            call_attn_to_pwd_prompt_if_needed=lambda: None,
                            print=lambda *args, **kwargs: None):
                installer.create_group('input')
        assert routes and routes[0] == expected_route, (distro_id, variant_id, routes)
    return True


def main():
    tests = [
        test_predicate_over_systems,
        test_marker_path_named_in_reason,
        test_dispatch_follows_decision,
        test_dispatch_names_what_was_seen,
        test_rpm_ostree_route_notes_bootc,
        test_bootc_note_probe_failures,
        test_image_build_route_installs_nothing,
        test_early_refusal,
        test_image_build_refusal,
        test_override_without_rpm_ostree_still_refused,
        test_early_refusal_runs_before_extension_step,
        test_group_route_follows_decision,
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
