#!/usr/bin/env python3
"""
tests/test_kglobalaccel_bash_version.py

Checks the bash version check in 'scripts/kglobalaccel-current-app.sh'. The script needs
bash 4.3 (a nameref with '[[ -v ]]' on an element through it), so it must refuse every
bash older than 4.3 and accept 4.3 and later.

BASH_VERSINFO is read-only, so the check is taken out of the script (the 'if' block that
reads BASH_VERSINFO, up to its 'fi'), the name is replaced by a plain array the test sets,
and the block runs in bash with version numbers from 3.2 to 6.0. The script itself is not
run: the rest of it talks to the session's shortcut service.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261223'

import os
import sys
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

SCRIPT_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'kglobalaccel-current-app.sh')

# (major, minor, patch) and whether the script should go on. Not in order, with a repeat of
# a major number after a gap, so the cases are not a simple step pattern.
VERSION_CASES = [
    ((4, 2, 53), False),
    ((5, 2, 37), True),
    ((3, 2, 57), False),
    ((4, 3, 0), True),
    ((4, 0, 0), False),
    ((6, 0, 0), True),
    ((4, 4, 23), True),
    ((4, 1, 17), False),
    ((5, 0, 0), True),
]


def _version_check_block():
    """The 'if' block of the script that reads BASH_VERSINFO, as lines up to its 'fi'."""
    with open(SCRIPT_PATH, encoding='utf-8') as script_file:
        lines = script_file.read().splitlines()
    starts = [index for index, line in enumerate(lines)
                if line.startswith('if ') and 'BASH_VERSINFO' in line]
    assert len(starts) == 1, f'version check lines: {starts}'
    end = lines.index('fi', starts[0])
    return lines[starts[0]:end + 1]


def test_bash_version_check():
    block = _version_check_block()
    block_text = '\n'.join(block).replace('BASH_VERSINFO', 'fake_versinfo')
    assert 'BASH_VERSINFO' not in block_text
    for (major, minor, patch), goes_on in VERSION_CASES:
        program = (f'fake_versinfo=({major} {minor} {patch} 1 release x86_64)\n'
                    f'{block_text}\necho "went on"\nexit 0\n')
        result = subprocess.run(['bash', '-c', program], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, universal_newlines=True, timeout=30)
        label = f'bash {major}.{minor}.{patch}: {result!r}'
        assert result.stderr == '', label
        if goes_on:
            assert result.returncode == 0 and result.stdout == 'went on\n', label
        else:
            assert result.returncode == 1, label
            assert result.stdout == 'This script requires Bash version 4.3 or higher.\n', label
    return True


def main() -> int:
    test_fns = [
        test_bash_version_check,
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
