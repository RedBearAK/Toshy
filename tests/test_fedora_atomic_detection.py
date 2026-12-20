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
    put on PATH for the duration of a 'with' block."""

    def __init__(self, ostree_booted: 'bool', commands: 'list[str]'):
        self.scratch = tempfile.mkdtemp(prefix='toshy-fedora-atomic-test-')
        self.marker_path = os.path.join(self.scratch, 'run', 'ostree-booted')
        if ostree_booted:
            os.makedirs(os.path.dirname(self.marker_path))
            with open(self.marker_path, 'w') as marker_file:
                marker_file.write('')
        self.tool_dir = os.path.join(self.scratch, 'bin')
        os.makedirs(self.tool_dir)
        for command in commands:
            tool_path = os.path.join(self.tool_dir, command)
            with open(tool_path, 'w') as tool_file:
                # 'rpm -q' answers "not installed" for every package
                tool_file.write('#!/bin/sh\nexit 1\n')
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

# (label, os-release ID, VARIANT_ID, '/run/ostree-booted' exists, commands on PATH,
#  '--override-distro' value, expected decision, text the reason must contain)
PREDICATE_CASES = [
    ('stock Silverblue 45, no dnf', 'fedora', 'silverblue', True, ['rpm-ostree', 'rpm'],
        None, True, "VARIANT_ID 'silverblue'"),
    ('stock Kinoite with a dnf', 'fedora', 'kinoite', True, ['rpm-ostree', 'dnf', 'rpm'],
        None, True, "'rpm-ostree' is at"),
    ('a variant name in no list', 'fedora', 'cosmic-atomic', True, ['rpm', 'rpm-ostree'],
        None, True, "VARIANT_ID 'cosmic-atomic'"),
    ('Fedora CoreOS', 'fedora', 'coreos', True, ['rpm-ostree'],
        None, True, 'image-based'),
    ('Bazzite by its own ID, no markers', 'bazzite', 'bazzite-gnome-nvidia', False, [],
        None, True, "'bazzite' is in the Fedora atomic list"),
    ('Fedora Workstation with rpm-ostree installed', 'fedora', 'workstation', False,
        ['dnf', 'rpm', 'rpm-ostree'], None, False, 'package-based'),
    ('Fedora with a stray marker, no rpm-ostree', 'fedora', 'workstation', True,
        ['dnf', 'rpm'], None, False, "no 'rpm-ostree' command"),
    ('Nobara booted from ostree', 'nobara', 'none_detected', True, ['rpm-ostree'],
        None, True, "distro ID 'nobara'"),
    ('Ultramarine, package-based', 'ultramarine', 'flagship', False, ['dnf'],
        None, False, "distro ID 'ultramarine'"),
    ('Endless OS, ostree without rpm-ostree', 'endless', 'none_detected', True, [],
        None, False, 'not a Fedora-family ID'),
    ('openSUSE with ostree and rpm-ostree', 'opensuse-tumbleweed', 'none_detected', True,
        ['rpm-ostree', 'zypper'], None, False, 'not a Fedora-family ID'),
    ('override to silverblue on Workstation', 'fedora', 'workstation', False, ['dnf'],
        'Silverblue', True, "'silverblue' is in the Fedora atomic list"),
    ('override to fedora on Silverblue', 'fedora', 'silverblue', True, ['rpm-ostree'],
        'fedora', False, "'--override-distro'"),
    ('override to kinoite on Silverblue', 'fedora', 'silverblue', True, ['rpm-ostree'],
        'kinoite', True, "'kinoite' is in the Fedora atomic list"),
]


def test_predicate_over_systems():
    for (label, distro_id, variant_id, ostree_booted, commands, override,
            expected, reason_part) in PREDICATE_CASES:
        decision, reason = _check(distro_id, variant_id, ostree_booted, commands, override)
        assert decision is expected, (label, decision, reason)
        assert reason_part in reason, (label, reason)
        assert '\n' not in reason, (label, reason)
    return True


def test_marker_path_named_in_reason():
    """The reason names the marker file as it was looked up."""
    env_ctx, cnfg = _env('fedora', 'sericea')
    with _Host(True, ['rpm-ostree']) as host:
        with _Patched(env_ctx=env_ctx, cnfg=cnfg, ostree_booted_path=host.marker_path):
            decision, reason = installer.fedora_atomic_check()
            assert decision is True, reason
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


def _install(distro_id, variant_id, ostree_booted, commands, override=None):
    """Run install_distro_pkgs() with a recording package installer. Returns
    (calls to install_pkg_list, printed lines, cnfg.pkgs_for_distro)."""
    env_ctx, cnfg = _env(distro_id, variant_id, override)
    recorder = _InstallRecorder()
    printed = []
    with _Host(ostree_booted, commands) as host:
        with _Patched(env_ctx=env_ctx, cnfg=cnfg, ostree_booted_path=host.marker_path,
                        native_pkg_installer=recorder, pkg_groups_map=_fake_pkg_groups(),
                        print=lambda *args, **kwargs: printed.append(' '.join(map(str, args))),
                        call_attn_to_pwd_prompt_if_needed=lambda: None,
                        show_task_completed_msg=lambda *args, **kwargs: None,
                        safe_shutdown=_raise_exit):
            installer.install_distro_pkgs()
    return recorder.calls, printed, cnfg.pkgs_for_distro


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
    ('stray marker, no rpm-ostree', 'fedora', 'kde', True, ['rpm', 'dnf'], None,
        'dnf', 'list-for-dnf'),
    ('override to fedora on Kinoite', 'fedora', 'kinoite', True, ['rpm-ostree', 'rpm'],
        'fedora', 'dnf', 'list-for-dnf'),
    ('override to silverblue on Workstation', 'fedora', 'workstation', False, ['rpm', 'dnf'],
        'silverblue', 'rpm-ostree', 'list-for-rpm-ostree'),
]


def test_dispatch_follows_decision():
    for (label, distro_id, variant_id, ostree_booted, commands, override,
            pkg_mgr, list_marker) in DISPATCH_CASES:
        calls, printed, pkgs = _install(distro_id, variant_id, ostree_booted, commands, override)
        assert len(calls) == 1, (label, calls, printed)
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
    calls, printed, pkgs = _install('fedora', 'silverblue', True, ['rpm-ostree', 'rpm'])
    check_line = [line for line in printed if line.startswith('Fedora atomic check: ')][0]
    assert "VARIANT_ID 'silverblue'" in check_line, check_line
    assert "ostree-booted' exists" in check_line, check_line
    return True


########################################################################################
# refuse_missing_fedora_pkg_mgr(): before the GNOME extension step

def _refuse(distro_id, variant_id, ostree_booted, commands, override=None, **cnfg_values):
    """Returns ('continued' or 'stopped', error lines)."""
    env_ctx, cnfg = _env(distro_id, variant_id, override)
    for name, value in cnfg_values.items():
        setattr(cnfg, name, value)
    errors = []
    with _Host(ostree_booted, commands) as host:
        with _Patched(env_ctx=env_ctx, cnfg=cnfg, ostree_booted_path=host.marker_path,
                        error=lambda text, *args, **kwargs: errors.append(text),
                        print=lambda *args, **kwargs: None, safe_shutdown=_raise_exit):
            try:
                installer.refuse_missing_fedora_pkg_mgr()
                return 'continued', errors
            except SystemExit:
                return 'stopped', errors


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
        ('stray marker, no package manager', 'fedora', 'workstation', True, ['rpm'], None, {},
            'stopped', "'dnf'"),
    ]
    for (label, distro_id, variant_id, ostree_booted, commands, override, cnfg_values,
            expected, named_cmd) in cases:
        outcome, errors = _refuse(distro_id, variant_id, ostree_booted, commands, override,
                                    **cnfg_values)
        assert outcome == expected, (label, outcome, errors)
        if named_cmd:
            assert named_cmd in errors[0], (label, errors)
            assert any(line.startswith('Fedora atomic check: ') for line in errors), errors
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
            ('fedora', 'workstation', True, ['dnf'], 'groupadd'),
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
        test_early_refusal,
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
