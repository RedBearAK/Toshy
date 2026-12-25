#!/usr/bin/env python3
"""
tests/test_reinstall_link_parity.py

Checks that 'scripts/bin/toshy-reinstall.sh' decides about the Home Manager runtime link the
same way runtime_link_state() in 'setup_toshy.py' does (and so the same way the launcher seam
does, which 'tests/test_runtime_link_state.py' compares with runtime_link_state()). Outside
NixOS the script must refuse, before its question and before the bootstrap, whenever
runtime_link_state() is not 'absent', and must go on to the question when it is 'absent'. On
NixOS the refusal must not fire.

Each case builds a scratch home folder with the builders of 'test_runtime_link_state.py',
asks runtime_link_state() for its verdict and the place it took (the script looks at the same
two places in the same order: '$XDG_STATE_HOME/toshy/runtime', then
'~/.local/state/toshy/runtime'), and runs the script in bash, from the scratch folder, with:
  - a minimal environment: HOME, PATH, LANG and XDG_STATE_HOME as the case requires;
  - a copy of the script in which '/etc/os-release' names a scratch os-release file and
    '/etc/nixos/flake.nix' a scratch path that does not exist (the script has no override
    for either; the copy changes only those paths, and the test fails if they move);
  - a stand-in '~/.config/toshy/scripts/bootstrap.sh' in the scratch home and stand-ins for
    curl, wget, git, sudo, nix, nixos-rebuild and home-manager first on PATH, which only
    record that they were called;
  - "n" and then "y" on stdin, so a run that reaches the bootstrap reaches the stand-in.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261224'

import os
import sys
import shutil
import tempfile
import subprocess

REPO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

# Importing the sibling module imports the installer with sys.path, sys.prefix, the
# environment and print() saved and restored around it (see that module's docstring).
from tests import test_runtime_link_state as link_cases

REINSTALL_PATH = os.path.join(REPO_DIR, 'scripts', 'bin', 'toshy-reinstall.sh')
OS_RELEASE_PATH = '/etc/os-release'
SYSTEM_FLAKE_PATH = '/etc/nixos/flake.nix'
STAND_IN_TOOLS = ('curl', 'wget', 'git', 'sudo', 'nix', 'nixos-rebuild', 'home-manager')

# The refusal names what it found: 'link' for a symbolic link, else 'folder' or 'file'. It
# starts with 'ERROR: ' except for a link with a usable python, the normal state of the route.
REFUSAL_TEXT = 'Found a Toshy runtime '
NORMAL_PATH_TEXT = 'This usually works but could potentially break'
CANCEL_TEXT = 'Toshy reinstall canceled.'
NO_FLAKE_TEXT = 'ERROR: No system flake with a \'toshy\' input was found'

# Non-NixOS os-release contents, varied per case; one has no ID line at all.
OTHER_OS_RELEASES = (
    'NAME="openSUSE Tumbleweed"\nID="opensuse-tumbleweed"\nID_LIKE="opensuse suse"\n',
    'NAME="Fedora Linux"\nID=fedora\n',
    'NAME="Ubuntu"\nID=ubuntu\nID_LIKE=debian\n',
    'NAME="Some distro without an ID line"\n',
    'NAME="NixOS-like name"\nID=nixos-derivative\n',
)
NIXOS_OS_RELEASES = (
    'NAME=NixOS\nID=nixos\n',
    'NAME="NixOS"\nID="nixos"\nVERSION_ID="25.11"\n',
)


def _require_bash():
    """Return the path of bash, or skip loudly (pytest) / raise (standalone) without it."""
    bash_path = shutil.which('bash')
    if bash_path is None:
        skip_msg = 'SKIPPED: no bash on PATH, toshy-reinstall.sh parity was NOT checked'
        print(skip_msg, file=sys.stderr)
        if 'pytest' in sys.modules:
            sys.modules['pytest'].skip(skip_msg)
        raise AssertionError(skip_msg)
    return bash_path


def _write_file(file_path, file_text, mode=0o644):
    os.makedirs(os.path.dirname(file_path), exist_ok=True)
    with open(file_path, 'w') as out_file:
        out_file.write(file_text)
    os.chmod(file_path, mode)


def _make_script_copy(scratch_path):
    """Copy the script with the os-release and system flake paths moved into scratch."""
    with open(REINSTALL_PATH) as script_file:
        script_text = script_file.read()
    os_release_cnt = script_text.count(OS_RELEASE_PATH)
    flake_cnt = script_text.count(SYSTEM_FLAKE_PATH)
    assert os_release_cnt == 2, (
        f'expected 2 mentions of {OS_RELEASE_PATH!r} in the script, found {os_release_cnt}: '
        'update this test to how the script reads the distro ID')
    assert flake_cnt == 1, (
        f'expected 1 mention of {SYSTEM_FLAKE_PATH!r} in the script, found {flake_cnt}')
    os_release_copy = os.path.join(scratch_path, 'etc', 'os-release')
    flake_copy = os.path.join(scratch_path, 'etc', 'nixos-missing', 'flake.nix')
    script_text = script_text.replace(OS_RELEASE_PATH, os_release_copy)
    script_text = script_text.replace(SYSTEM_FLAKE_PATH, flake_copy)
    script_copy = os.path.join(scratch_path, 'toshy-reinstall-copy.sh')
    _write_file(script_copy, script_text, 0o755)
    return script_copy, os_release_copy


def _make_stand_ins(home_path, scratch_path):
    """Stand-in bootstrap in the scratch home and stand-in tools on a PATH folder. Each
    appends its name and arguments to a call log and exits; 'nix --version' prints nothing,
    as from an unknown Nix. Returns (stand-in bin folder, call log)."""
    call_log = os.path.join(scratch_path, 'stand-in-calls.log')
    bootstrap_path = os.path.join(home_path, '.config', 'toshy', 'scripts', 'bootstrap.sh')
    _write_file(bootstrap_path, f'#!/bin/sh\necho bootstrap >> \'{call_log}\'\nexit 0\n', 0o755)
    stand_in_bin = os.path.join(scratch_path, 'stand-in-bin')
    for tool_name in STAND_IN_TOOLS:
        _write_file(os.path.join(stand_in_bin, tool_name),
                    f'#!/bin/sh\necho "{tool_name} $*" >> \'{call_log}\'\nexit 1\n', 0o755)
    return stand_in_bin, call_log


def _read_calls(call_log):
    """The calls recorded, one string each, without the read-only 'nix --version' that
    the refusal makes to choose the spelling of its advice."""
    if not os.path.exists(call_log):
        return []
    with open(call_log) as log_file:
        return [call.strip() for call in log_file.read().splitlines()
                if call.strip() != 'nix --version']


def _run_script(bash_path, script_copy, home_path, state_home, stand_in_bin, answer,
                work_dir):
    script_env = {
        'HOME': home_path,
        'PATH': f'{stand_in_bin}:/usr/bin:/bin',
        'LANG': 'C',
    }
    if state_home is not None:
        script_env['XDG_STATE_HOME'] = state_home
    return subprocess.run([bash_path, script_copy], env=script_env, input=f'{answer}\n',
                            cwd=work_dir, capture_output=True, text=True, check=False,
                            timeout=30)


def _check_case(case_name, build_fn, expected_state, state_home_kind='unset',
                other_release_idx=0, nixos_release_idx=0, expected_place='xdg'):
    """Build a scratch home, compare runtime_link_state() with what the script does.
    state_home_kind: one of link_cases.STATE_HOME_KINDS ('unset', 'moved' for a folder
    outside the home, 'default', 'default-slashes', 'relative', 'empty').
    build_fn(home, xdg_link, default_link, scratch) gets the '$XDG_STATE_HOME/toshy/runtime'
    path as XDG_STATE_HOME spells it (None when unset or empty) and the default place.
    expected_place: 'xdg' or 'default', the place the link must be taken from (for 'absent',
    the place runtime_link_state() names); 'xdg' falls back to the default place when
    XDG_STATE_HOME is unset or ignored."""
    bash_path = _require_bash()
    scratch_path = tempfile.mkdtemp(prefix='toshy-reinstall-test-')
    try:
        home_path = os.path.join(scratch_path, 'home')
        os.makedirs(home_path)
        state_home, taken_state_dir = link_cases.state_home_for(state_home_kind, home_path,
                                                                scratch_path)
        default_link = os.path.join(home_path, '.local', 'state', 'toshy', 'runtime')
        xdg_link = None
        if state_home:
            xdg_link = os.path.join(scratch_path, state_home, 'toshy', 'runtime')
            os.makedirs(os.path.dirname(xdg_link), exist_ok=True)
        os.makedirs(os.path.dirname(default_link), exist_ok=True)
        build_fn(home_path, xdg_link, default_link, scratch_path)
        link_path = default_link
        if expected_place == 'xdg' and taken_state_dir is not None:
            link_path = os.path.join(taken_state_dir, 'toshy', 'runtime')

        installer_link, installer_state = link_cases._installer_verdict(home_path, state_home,
                                                                        scratch_path)
        assert installer_link == link_path, (
            f'{case_name}: installer link {installer_link!r}, expected {link_path!r}')
        assert installer_state == expected_state, (
            f'{case_name}: installer says {installer_state!r}, expected {expected_state!r}')

        script_copy, os_release_copy = _make_script_copy(scratch_path)
        stand_in_bin, call_log = _make_stand_ins(home_path, scratch_path)
        expect_refusal = installer_state != 'absent'

        # Outside NixOS
        _write_file(os_release_copy, OTHER_OS_RELEASES[other_release_idx])
        for answer in ('n', 'y'):
            if os.path.exists(call_log):
                os.remove(call_log)
            proc = _run_script(bash_path, script_copy, home_path, state_home,
                                stand_in_bin, answer, scratch_path)
            run_label = f'{case_name}, not NixOS, answer {answer!r}'
            calls_lst = _read_calls(call_log)
            if expect_refusal:
                assert proc.returncode == 1, (
                    f'{run_label}: exit {proc.returncode}, expected 1; out {proc.stdout!r}')
                link_kind = link_cases.installer.runtime_link_kind(link_path)
                assert f'{REFUSAL_TEXT}{link_kind} at \'{link_path}\'' in proc.stdout, (
                    f'{run_label}: no refusal naming the {link_kind} {link_path!r}; '
                    f'out {proc.stdout!r}')
                assert NORMAL_PATH_TEXT not in proc.stdout, (
                    f'{run_label}: reached the question despite the link ({installer_state})')
                assert calls_lst == [], f'{run_label}: stand-ins were called: {calls_lst}'
            else:
                assert REFUSAL_TEXT not in proc.stdout, (
                    f'{run_label}: refused without a link; out {proc.stdout!r}')
                assert NORMAL_PATH_TEXT in proc.stdout, (
                    f'{run_label}: did not reach the question; out {proc.stdout!r}')
                assert proc.returncode == 0, (
                    f'{run_label}: exit {proc.returncode}, expected 0; err {proc.stderr!r}')
                if answer == 'n':
                    assert CANCEL_TEXT in proc.stdout, f'{run_label}: no cancel message'
                    assert calls_lst == [], f'{run_label}: stand-ins were called: {calls_lst}'
                else:
                    assert calls_lst == ['bootstrap'], (
                        f'{run_label}: expected the bootstrap stand-in alone, got {calls_lst}')

        # On NixOS the refusal must not fire; the run stops at the missing system flake.
        _write_file(os_release_copy, NIXOS_OS_RELEASES[nixos_release_idx])
        for answer in ('n', 'y'):
            if os.path.exists(call_log):
                os.remove(call_log)
            proc = _run_script(bash_path, script_copy, home_path, state_home,
                                stand_in_bin, answer, scratch_path)
            run_label = f'{case_name}, NixOS, answer {answer!r}'
            assert REFUSAL_TEXT not in proc.stdout, (
                f'{run_label}: refused on NixOS; out {proc.stdout!r}')
            assert NORMAL_PATH_TEXT not in proc.stdout, (
                f'{run_label}: took the non-NixOS path; out {proc.stdout!r}')
            assert proc.returncode == 1 and NO_FLAKE_TEXT in proc.stdout, (
                f'{run_label}: exit {proc.returncode}; out {proc.stdout!r}')
            calls_lst = _read_calls(call_log)
            assert calls_lst == [], f'{run_label}: stand-ins were called: {calls_lst}'
        return True
    finally:
        shutil.rmtree(scratch_path, ignore_errors=True)


def _at_selected_place(single_build_fn):
    """Wrap a one-place builder of link_cases to build at the place XDG_STATE_HOME selects:
    the XDG place when there is one, else the default place."""
    def build_fn(home_path, xdg_link, default_link, scratch_path):
        single_build_fn(home_path, xdg_link or default_link, scratch_path)
    return build_fn


def test_reinstall_no_link():
    return _check_case('no link', _at_selected_place(link_cases._build_no_link), 'absent')


def test_reinstall_dangling_link():
    return _check_case('dangling link', _at_selected_place(link_cases._build_dangling_link),
                        'broken', other_release_idx=1)


def test_reinstall_link_without_python():
    return _check_case('link to a folder without bin/python',
                        _at_selected_place(link_cases._build_link_without_python), 'broken',
                        other_release_idx=3, nixos_release_idx=1)


def test_reinstall_link_with_python():
    return _check_case('link to a folder with executable bin/python',
                        _at_selected_place(link_cases._build_link_with_python), 'valid',
                        other_release_idx=2)


def test_reinstall_real_folder_with_python():
    return _check_case('real folder in place of the link, with executable bin/python',
                        _at_selected_place(link_cases._build_real_folder_with_python), 'valid',
                        other_release_idx=4)


def test_reinstall_python_not_executable():
    return _check_case('link with a bin/python that is not executable',
                        _at_selected_place(link_cases._build_link_with_python_not_executable),
                        'broken', nixos_release_idx=1)


def test_reinstall_link_under_xdg_state_home():
    return _check_case('valid link under a non-default XDG_STATE_HOME',
                        _at_selected_place(link_cases._build_link_with_python), 'valid',
                        state_home_kind='moved', other_release_idx=1)


def test_reinstall_dangling_link_under_xdg_state_home():
    return _check_case('dangling link under a non-default XDG_STATE_HOME',
                        _at_selected_place(link_cases._build_dangling_link), 'broken',
                        state_home_kind='moved', other_release_idx=3)


def test_reinstall_link_at_default_place_with_moved_xdg_state_home():
    return _check_case('valid link at the default place, XDG_STATE_HOME elsewhere without one',
                        link_cases._build_valid_at_default_only, 'valid',
                        state_home_kind='moved', other_release_idx=2, nixos_release_idx=1,
                        expected_place='default')


def test_reinstall_link_with_empty_xdg_state_home():
    return _check_case('valid link at the default place, XDG_STATE_HOME set to the empty string',
                        _at_selected_place(link_cases._build_link_with_python), 'valid',
                        state_home_kind='empty')


def test_reinstall_links_at_both_places():
    return _check_case('XDG_STATE_HOME elsewhere, valid links with different targets at both '
                        'places', link_cases._build_valid_at_both_places, 'valid',
                        state_home_kind='moved', other_release_idx=4)


def test_reinstall_dangling_at_xdg_valid_at_default():
    return _check_case('XDG_STATE_HOME elsewhere, dangling link there and a valid one at the '
                        'default place', link_cases._build_dangling_at_xdg_valid_at_default,
                        'broken', state_home_kind='moved', other_release_idx=1,
                        nixos_release_idx=1)


def test_reinstall_hand_made_link():
    return _check_case('XDG_STATE_HOME elsewhere, hand-made link there to the default place',
                        link_cases._build_hand_made_link_to_default, 'valid',
                        state_home_kind='moved', other_release_idx=3)


def test_reinstall_no_link_at_either_place():
    return _check_case('XDG_STATE_HOME elsewhere, no link at either place',
                        link_cases._build_nothing, 'absent', state_home_kind='moved',
                        other_release_idx=2)


def test_reinstall_relative_xdg_ignored():
    return _check_case('relative XDG_STATE_HOME with a valid link under it, nothing at the '
                        'default place', link_cases._build_valid_at_ignored_place_only,
                        'absent', state_home_kind='relative', expected_place='default')


def test_reinstall_relative_xdg_ignored_dangling_default():
    return _check_case('relative XDG_STATE_HOME with a valid link under it, dangling link at '
                        'the default place',
                        link_cases._build_valid_at_ignored_place_dangling_at_default,
                        'broken', state_home_kind='relative', other_release_idx=1,
                        expected_place='default')


def test_reinstall_xdg_equal_to_default():
    return _check_case('XDG_STATE_HOME set to the default folder with trailing slashes, '
                        'valid link there', link_cases._build_valid_at_default_only, 'valid',
                        state_home_kind='default-slashes', other_release_idx=3,
                        expected_place='default')


def main() -> int:
    test_fns = [
        test_reinstall_no_link,
        test_reinstall_dangling_link,
        test_reinstall_link_without_python,
        test_reinstall_link_with_python,
        test_reinstall_real_folder_with_python,
        test_reinstall_python_not_executable,
        test_reinstall_link_under_xdg_state_home,
        test_reinstall_dangling_link_under_xdg_state_home,
        test_reinstall_link_at_default_place_with_moved_xdg_state_home,
        test_reinstall_link_with_empty_xdg_state_home,
        test_reinstall_links_at_both_places,
        test_reinstall_dangling_at_xdg_valid_at_default,
        test_reinstall_hand_made_link,
        test_reinstall_no_link_at_either_place,
        test_reinstall_relative_xdg_ignored,
        test_reinstall_relative_xdg_ignored_dangling_default,
        test_reinstall_xdg_equal_to_default,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
