#!/usr/bin/env python3
"""
tests/test_state_home_slashes.py

Checks how the three shell scripts that look for the runtime link drop the trailing slashes
of XDG_STATE_HOME ('scripts/toshy-runtime-env.sh', 'scripts/bin/toshy-reinstall.sh',
'nix/install-user-files.sh'): the result must equal Python's rstrip('/'), which
runtime_link_places() in 'setup_toshy.py' uses, for values with a newline, bytes that are not
valid UTF-8 and only slashes, under a UTF-8 and the C locale; the locale must be as it was
after; and 100,000 trailing slashes must take well under the time limit (removing one slash
per pass took about 47 s for 50,000).

Each script's block that starts at 'if [[ "${XDG_STATE_HOME:-}" == /* ]]; then' and ends at
the next 'fi' in the first column is cut out and run in bash with the value in the
environment; the test fails if the block is not found. The seam and the installer are also
compared end to end ('tests/test_runtime_link_state.py') with a link under a folder whose name
holds a newline and a byte that is not valid UTF-8, named with trailing slashes.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261213'

import os
import sys
import time
import shutil
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR     # noqa: E402

from tests import test_runtime_link_state as link_cases

# (script, the variable that holds the trimmed value)
SCRIPT_ITEMS = (
    (os.path.join(SHIPPED_DIR, 'scripts', 'toshy-runtime-env.sh'), '_toshy_state_home'),
    (os.path.join(SHIPPED_DIR, 'scripts', 'bin', 'toshy-reinstall.sh'), 'state_home'),
    (os.path.join(REPO_DIR, 'nix', 'install-user-files.sh'), 'state_home'),
)
BLOCK_START = 'if [[ "${XDG_STATE_HOME:-}" == /* ]]; then'
TIME_LIMIT_SECONDS = 10

TRIM_VALUES = [
    b'/home/someone/state', b'/home/someone/state/', b'/home/someone/state///', b'/', b'///',
    b'/a\nb//', b'/a\n//', b'/\n/', b'/caf\xe9/x//', b'/\xff//', b'/\xff', b'/zo\xc3\xab//',
    b'/a/\xc3//', b'/a/b\\//', b'/tab\there/', b'/x/../y//',
]


def _block_text(script_path):
    with open(script_path, 'r', encoding='utf-8') as script_file:
        script_lines = script_file.read().split('\n')
    start_idx = script_lines.index(BLOCK_START)
    end_idx = script_lines.index('fi', start_idx)
    return '\n'.join(script_lines[start_idx:end_idx + 1])


def _run_block(script_path, value_name, state_home, locale_env):
    """Run the script's block with XDG_STATE_HOME = state_home (bytes). Returns (the trimmed
    value as bytes, LC_ALL after the block or 'unset', whether '.' matches 'é' after, the
    time taken)."""
    runner_text = ('_toshy_default_link="$HOME/.local/state/toshy/runtime"\n'
                   'runtime_link_places=()\n'
                   + _block_text(script_path) + '\n'
                   f'printf "%s" "${{{value_name}-}}"\n'
                   'printf "\\0%s\\0" "${LC_ALL-unset}"\n'
                   'if [[ "é" =~ ^.$ ]]; then printf one; else printf more; fi\n')
    block_env = {b'PATH': b'/usr/bin:/bin', b'HOME': b'/home/someone',
                 b'XDG_STATE_HOME': state_home}
    block_env.update({key.encode(): value.encode() for key, value in locale_env.items()})
    started = time.monotonic()
    proc = subprocess.run(['bash', '-c', runner_text], env=block_env, capture_output=True,
                            check=False, timeout=TIME_LIMIT_SECONDS)
    elapsed = time.monotonic() - started
    assert proc.returncode == 0, (script_path, proc.stderr)
    value_bytes, lc_all_bytes, regex_bytes = proc.stdout.split(b'\0')
    return value_bytes, lc_all_bytes.decode(), regex_bytes == b'one', elapsed


def test_trim_matches_python():
    """Each script's result equals rstrip('/') (the empty string for slashes only, which the
    scripts then join to '/toshy/runtime' as Python joins '/'), and the locale is as before."""
    for locale_env, utf8_regex in (({'LANG': 'C.UTF-8'}, True), ({'LC_ALL': 'C.UTF-8'}, True),
                                   ({'LANG': 'C'}, False)):
        for script_path, value_name in SCRIPT_ITEMS:
            for state_home in TRIM_VALUES:
                value_bytes, lc_all_text, one_char, _ = _run_block(
                    script_path, value_name, state_home, locale_env)
                case_name = (os.path.basename(script_path), locale_env, state_home[:30])
                assert value_bytes == state_home.rstrip(b'/'), (case_name, value_bytes)
                assert lc_all_text == locale_env.get('LC_ALL', 'unset'), (case_name, lc_all_text)
                assert one_char == utf8_regex, (case_name, 'locale not restored')
    return True


def test_trim_time_with_many_slashes():
    """100,000 trailing slashes, with a byte that is not valid UTF-8 before them, under a
    UTF-8 locale: each script trims them in a few seconds at most."""
    state_home = b'/home/someone/st\xffate' + b'/' * 100000
    for script_path, value_name in SCRIPT_ITEMS:
        value_bytes, _, _, elapsed = _run_block(
            script_path, value_name, state_home, {'LANG': 'C.UTF-8'})
        assert value_bytes == b'/home/someone/st\xffate', value_bytes[:40]
        assert elapsed < TIME_LIMIT_SECONDS / 2, (os.path.basename(script_path), elapsed)
    return True


def _seam_runtime_dir(home_path, state_home):
    """Source the seam with this home and XDG_STATE_HOME; the runtime folder it exports.
    (link_cases._seam_verdict() reads the output as text, which a path holding a byte that
    is not valid UTF-8 cannot be.)"""
    seam_env = {key: value for key, value in os.environb.items()
                if key not in (b'TOSHY_RUNTIME_DIR', b'XDG_STATE_HOME', b'TOSHY_PYTHON')}
    seam_env[b'HOME'] = os.fsencode(home_path)
    seam_env[b'XDG_STATE_HOME'] = os.fsencode(state_home)
    script = f'source \'{link_cases.SEAM_PATH}\' || exit 3; printf "%s" "$TOSHY_RUNTIME_DIR"'
    proc = subprocess.run(['bash', '-c', script], env=seam_env, capture_output=True,
                            check=False, timeout=TIME_LIMIT_SECONDS)
    assert proc.returncode == 0, (proc.returncode, proc.stderr)
    return os.fsdecode(proc.stdout)


def test_seam_and_installer_agree_on_odd_folder():
    """A valid link under a folder named with a newline and a byte that is not valid UTF-8,
    XDG_STATE_HOME naming it with 3 and with 100,000 trailing slashes: the seam and the
    installer both find the link there."""
    scratch_path = tempfile.mkdtemp(prefix='toshy-state-slashes-')
    try:
        home_path = os.path.join(scratch_path, 'home')
        os.makedirs(home_path)
        state_home = os.path.join(scratch_path, os.fsdecode(b'state\nho\xffme'))
        link_dir = os.path.join(state_home, 'toshy')
        os.makedirs(link_dir)
        runtime_dir = os.path.join(scratch_path, 'runtime')
        link_cases._make_python(runtime_dir)
        os.symlink(runtime_dir, os.path.join(link_dir, 'runtime'))
        for slash_cnt in (3, 100000):
            named_state_home = state_home + '/' * slash_cnt
            seam_dir = _seam_runtime_dir(home_path, named_state_home)
            installer_place, installer_state = link_cases._installer_verdict(
                home_path, named_state_home)
            assert installer_state == 'valid', (slash_cnt, installer_state)
            assert installer_place == os.path.join(state_home, 'toshy', 'runtime'), installer_place
            assert os.path.realpath(seam_dir) == os.path.realpath(runtime_dir), seam_dir
        return True
    finally:
        shutil.rmtree(scratch_path, ignore_errors=True)


def main() -> int:
    test_fns = [
        test_trim_matches_python,
        test_trim_time_with_many_slashes,
        test_seam_and_installer_agree_on_odd_folder,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except (AssertionError, subprocess.TimeoutExpired) as test_err:
            print(f'FAIL {test_fn.__name__}: {str(test_err)[:300]}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
