#!/usr/bin/env python3
"""
tests/test_reinstall_lock_spelling.py

Checks when 'scripts/bin/toshy-reinstall.sh' retries a failed 'nix flake update toshy' with the
older 'nix flake lock --update-input' spelling on NixOS. The retry is for Nix before 2.19,
which lacks the newer spelling; on the reference Nix at 2.19 or later a failure is reported
once. Any 'nix --version' output that is not the plain 'nix (Nix) X.Y.Z' form keeps the retry.

Two parts:
  - the version parser old_lock_spelling_may_help() and nix_version_kind(), which it asks,
    cut out of the script and run in bash with version texts of several shapes;
  - the script itself on its NixOS path, from a copy in which '/etc/os-release' and
    '/etc/nixos/flake.nix' name scratch files (the script has no override for either; the
    test fails if those paths move), with stand-ins first on PATH for sudo (runs the rest of
    its command line, after '-n', marking it as run by root), hostname, nixos-rebuild and nix.
    The stand-in nix prints the version text the case gives for '--version' (root's, or the
    user's when not run through sudo) and fails every other call, recording each one.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261213'

import os
import sys
import shutil
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

SCRIPT_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'bin', 'toshy-reinstall.sh')
OS_RELEASE_PATH = '/etc/os-release'
SYSTEM_FLAKE_PATH = '/etc/nixos/flake.nix'
FUNCTION_STARTS = ('nix_version_kind() {', 'old_lock_spelling_may_help() {')
RETRY_TEXT = "Retrying with older 'nix flake lock' syntax..."
FAILURE_TEXT = 'ERROR: Could not update the flake input.'

# (version text, whether the older spelling is tried)
VERSION_CASES = [
    ('nix (Nix) 2.18.1', True),
    ('nix (Nix) 2.18.9', True),
    ('nix (Nix) 1.11.16', True),
    ('nix (Nix) 2.19.0', False),
    ('nix (Nix) 2.36.0', False),
    ('nix (Nix) 3.0.2', False),
    ('nix (Nix) 2.019.0', False),
    # A pre-release of 2.19 may predate the newer spelling: keep the retry.
    ('nix (Nix) 2.19.0pre20231101_abc', True),
    ('nix (Lix, like Nix) 2.91.1', True),
    ('', True),
    ('command not found', True),
    ('nix (Nix) 2.x.0', True),
    ('nix (Nix) 99999999.1.0', True),
    ('nix (Nix) 2.36.0\nSystem type: x86_64-linux', True),
    ('  nix (Nix) 2.36.0', True),
]


def _function_text():
    with open(SCRIPT_PATH, 'r', encoding='utf-8') as script_file:
        script_lines = script_file.read().split('\n')
    function_texts = []
    for function_start in FUNCTION_STARTS:
        start_idx = script_lines.index(function_start)
        end_idx = script_lines.index('}', start_idx)
        function_texts.append('\n'.join(script_lines[start_idx:end_idx + 1]))
    return '\n'.join(function_texts)


def test_version_parser():
    """old_lock_spelling_may_help() keeps the retry except on the plain reference Nix >= 2.19."""
    function_text = _function_text()
    runner_text = function_text + '\nif old_lock_spelling_may_help "$1"; then echo retry; else echo once; fi\n'
    failures = []
    for version_text, retry_expected in VERSION_CASES:
        run_result = subprocess.run(
            ['bash', '-c', runner_text, 'probe', version_text],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        expected_word = 'retry' if retry_expected else 'once'
        if run_result.stdout.strip() != expected_word or run_result.stderr:
            failures.append(f'{version_text!r}: got {run_result.stdout.strip()!r}, '
                            f'stderr {run_result.stderr.strip()!r}, expected {expected_word!r}')
    assert not failures, '; '.join(failures)
    print(f'PASS test_version_parser ({len(VERSION_CASES)} version texts)')
    return True


STAND_IN_NIX = '''#!/bin/sh
echo "nix $* (as root: ${TEST_AS_ROOT:-no})" >> "$TEST_CALL_LOG"
if [ "$1" = "--version" ]; then
    if [ "${TEST_AS_ROOT:-}" = yes ]; then
        printf '%s\\n' "$TEST_NIX_VERSION"
    else
        printf '%s\\n' "$TEST_USER_NIX_VERSION"
    fi
    exit 0
fi
echo "error: stand-in nix failure" >&2
exit 1
'''


def _run_nixos_path(version_text, user_version_text=None):
    scratch_path = tempfile.mkdtemp(prefix='toshy-lock-spelling-')
    try:
        home_path = os.path.join(scratch_path, 'home')
        stand_in_bin = os.path.join(scratch_path, 'bin')
        runtime_path = os.path.join(scratch_path, 'runtime')
        for folder_path in (home_path, stand_in_bin, os.path.join(runtime_path, 'bin'),
                            os.path.join(home_path, '.local', 'state', 'toshy')):
            os.makedirs(folder_path, exist_ok=True)
        os.symlink(sys.executable, os.path.join(runtime_path, 'bin', 'python'))
        os.symlink(runtime_path, os.path.join(home_path, '.local', 'state', 'toshy', 'runtime'))
        os_release_copy = os.path.join(scratch_path, 'os-release')
        with open(os_release_copy, 'w') as os_release_file:
            os_release_file.write('NAME=NixOS\nID=nixos\n')
        flake_copy = os.path.join(scratch_path, 'flake.nix')
        with open(flake_copy, 'w') as flake_file:
            flake_file.write('{ inputs.toshy.url = "github:RedBearAK/toshy/main"; }\n')
        with open(SCRIPT_PATH, 'r', encoding='utf-8') as script_file:
            script_text = script_file.read()
        assert OS_RELEASE_PATH in script_text and SYSTEM_FLAKE_PATH in script_text, \
            'the script no longer names the paths this test moves'
        script_text = script_text.replace(OS_RELEASE_PATH, os_release_copy)
        script_text = script_text.replace(SYSTEM_FLAKE_PATH, flake_copy)
        script_copy = os.path.join(scratch_path, 'toshy-reinstall.sh')
        with open(script_copy, 'w', encoding='utf-8') as copy_file:
            copy_file.write(script_text)
        stand_ins = {
            'nix': STAND_IN_NIX,
            'sudo': '#!/bin/sh\n[ "$1" = -n ] && shift\nexec env TEST_AS_ROOT=yes "$@"\n',
            'hostname': '#!/bin/sh\necho probehost\n',
            'nixos-rebuild': '#!/bin/sh\necho "nixos-rebuild $*" >> "$TEST_CALL_LOG"\nexit 1\n',
        }
        for stand_in_name, stand_in_text in stand_ins.items():
            stand_in_path = os.path.join(stand_in_bin, stand_in_name)
            with open(stand_in_path, 'w') as stand_in_file:
                stand_in_file.write(stand_in_text)
            os.chmod(stand_in_path, 0o755)
        call_log = os.path.join(scratch_path, 'calls.log')
        run_env = {
            'HOME': home_path,
            'PATH': stand_in_bin + os.pathsep + os.environ.get('PATH', '/usr/bin:/bin'),
            'LANG': 'C.UTF-8',
            'TEST_CALL_LOG': call_log,
            'TEST_NIX_VERSION': version_text,
            'TEST_USER_NIX_VERSION': (version_text if user_version_text is None
                                      else user_version_text),
        }
        run_result = subprocess.run(
            ['bash', script_copy], input='y\n', env=run_env, cwd=scratch_path,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
            timeout=60)
        call_lines = []
        if os.path.exists(call_log):
            with open(call_log) as call_file:
                call_lines = call_file.read().splitlines()
        return run_result, call_lines
    finally:
        shutil.rmtree(scratch_path, ignore_errors=True)


def _check_nixos_path(version_text, retry_expected, user_version_text=None):
    run_result, call_lines = _run_nixos_path(version_text, user_version_text)
    update_calls = [line for line in call_lines if ' flake update toshy ' in line + ' ']
    lock_calls = [line for line in call_lines if ' --update-input ' in line]
    assert run_result.returncode == 1, f'{version_text!r}: exit {run_result.returncode}'
    assert len(update_calls) == 1, f'{version_text!r}: update calls {update_calls}'
    assert len(lock_calls) == (1 if retry_expected else 0), \
        f'{version_text!r}: older-spelling calls {lock_calls}'
    assert (RETRY_TEXT in run_result.stdout) == retry_expected, \
        f'{version_text!r}: retry line shown is not {retry_expected}'
    assert run_result.stdout.count(FAILURE_TEXT) == 1, \
        f'{version_text!r}: failure line count in {run_result.stdout!r}'
    assert not any(line.startswith('nixos-rebuild') for line in call_lines), \
        f'{version_text!r}: went on to the rebuild'
    return True


def test_nixos_path_current_nix_one_attempt():
    """On Nix 2.36 a failed update is reported once, without the older spelling."""
    _check_nixos_path('nix (Nix) 2.36.0', False)
    print('PASS test_nixos_path_current_nix_one_attempt')
    return True


def test_nixos_path_older_nix_retries():
    """On Nix 2.18 a failed update is tried again with the older spelling."""
    _check_nixos_path('nix (Nix) 2.18.1', True)
    print('PASS test_nixos_path_older_nix_retries')
    return True


def test_nixos_path_other_implementation_retries():
    """Another implementation's version text keeps the retry."""
    _check_nixos_path('nix (Lix, like Nix) 2.91.1', True)
    print('PASS test_nixos_path_other_implementation_retries')
    return True


def test_nixos_path_asks_the_nix_that_runs_the_update():
    """The version comes from the nix that sudo runs, not the user's: root's 2.18 with the
    user's 2.36 retries; root's 2.36 with the user's 2.18 does not."""
    _check_nixos_path('nix (Nix) 2.18.1', True, user_version_text='nix (Nix) 2.36.0')
    _check_nixos_path('nix (Nix) 2.36.0', False, user_version_text='nix (Nix) 2.18.1')
    print('PASS test_nixos_path_asks_the_nix_that_runs_the_update')
    return True


def main():
    test_fns = [
        test_version_parser,
        test_nixos_path_current_nix_one_attempt,
        test_nixos_path_older_nix_retries,
        test_nixos_path_other_implementation_retries,
        test_nixos_path_asks_the_nix_that_runs_the_update,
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
