#!/usr/bin/env python3
"""
tests/test_shebang_paths.py

Checks that the project's shell scripts start with a shebang line that works on systems
without a merged /usr. On such a system (PCLinuxOS, for one) only '/bin/bash' exists, so a
script that starts with '#!/usr/bin/bash' fails with "bad interpreter" before any of it runs.

- A fence: every tracked shell script outside 'vendors/' (a file whose first line names a
  shell, directly or through 'env', or whose name ends in '.sh') must start with one of the
  lines in ALLOWED_SHEBANGS. A failure names each file and the line it starts with.
- The fence's classifier must still see the shell forms it is meant to catch, including the
  old '#!/usr/bin/bash' line, and leave Python and other interpreters alone.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261223'

import os
import sys
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR     # noqa: E402

# The forms a shell script may start with: bash found through 'env' (the project's usual
# form), and POSIX 'sh', which every system has at '/bin/sh' (used by 'scripts/bootstrap.sh',
# which must run before bash is installed).
ALLOWED_SHEBANGS = ('#!/usr/bin/env bash', '#!/bin/sh')

SHELL_NAMES = ('sh', 'ash', 'bash', 'dash', 'ksh', 'zsh')

# Third-party code copied in as it is upstream; not ours to change.
SKIPPED_PREFIXES = ('vendors/',)

FIRST_LINE_LIMIT = 512


def shebang_interpreter(first_line: 'str') -> 'str':
    """Return the name of the program a '#!' line runs ('bash' for both '#!/usr/bin/bash'
    and '#!/usr/bin/env bash'), or '' when the line is not a shebang or names nothing."""
    if not first_line.startswith('#!'):
        return ''
    words = first_line[2:].split()
    if not words:
        return ''
    program = os.path.basename(words[0])
    if program == 'env':
        rest = [word for word in words[1:] if not word.startswith('-') and '=' not in word]
        return os.path.basename(rest[0]) if rest else ''
    return program


def is_shell_script(rel_path: 'str', first_line: 'str') -> 'bool':
    return rel_path.endswith('.sh') or shebang_interpreter(first_line) in SHELL_NAMES


def tracked_files() -> 'list':
    """The repository's tracked files, as paths relative to REPO_DIR. Falls back to walking
    the folder (without '.git') when git cannot list them, so the fence still runs."""
    try:
        result = subprocess.run(['git', '-C', REPO_DIR, 'ls-files', '-z'],
                                capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        result = None
    if result is not None and result.returncode == 0 and result.stdout:
        return [name for name in result.stdout.decode('utf-8', 'surrogateescape').split('\0')
                if name]
    found_lst = []
    for dir_path, dir_names, file_names in os.walk(REPO_DIR):
        dir_names[:] = [name for name in dir_names if name not in ('.git', '__pycache__')]
        for name in file_names:
            found_lst.append(os.path.relpath(os.path.join(dir_path, name), REPO_DIR))
    return found_lst


def read_first_line(full_path: 'str') -> 'str':
    """The first line without its '\\n' (a '\\r' is kept, since it breaks a shebang too),
    or '' for a file that cannot be read as a regular file."""
    if os.path.islink(full_path) or not os.path.isfile(full_path):
        return ''
    try:
        with open(full_path, 'rb') as file:
            head = file.read(FIRST_LINE_LIMIT)
    except OSError:
        return ''
    return head.split(b'\n', 1)[0].decode('utf-8', 'replace')


def test_shell_scripts_found():
    """The fence must have something to check, or a broken file listing would pass it."""
    shell_cnt = 0
    for rel_path in tracked_files():
        if rel_path.startswith(SKIPPED_PREFIXES):
            continue
        if is_shell_script(rel_path, read_first_line(os.path.join(REPO_DIR, rel_path))):
            shell_cnt += 1
    assert shell_cnt >= 50, f'only {shell_cnt} shell scripts found under {REPO_DIR!r}'
    return True


def test_shell_shebangs_are_allowed_forms():
    """Every tracked shell script outside 'vendors/' starts with an allowed shebang line."""
    problems_lst = []
    for rel_path in sorted(tracked_files()):
        if rel_path.startswith(SKIPPED_PREFIXES):
            continue
        first_line = read_first_line(os.path.join(REPO_DIR, rel_path))
        if not is_shell_script(rel_path, first_line):
            continue
        if first_line not in ALLOWED_SHEBANGS:
            problems_lst.append(f"'{rel_path}' starts with {first_line!r}")
    assert not problems_lst, (
        'shell scripts must start with one of ' + ', '.join(repr(s) for s in ALLOWED_SHEBANGS)
        + " (a fixed path like '/usr/bin/bash' is missing on systems without a merged /usr):\n  "
        + '\n  '.join(problems_lst))
    return True


def test_classifier_sees_shell_forms():
    """The classifier must recognise the shell forms the fence is for, and pass others by."""
    shell_lines = ['#!/usr/bin/bash', '#!/bin/bash', '#!/usr/bin/sh', '#!/usr/bin/env bash',
                   '#!/usr/bin/env -S bash -e', '#! /bin/dash', '#!/usr/bin/zsh']
    other_lines = ['#!/usr/bin/env python3', '#!/usr/bin/python3 -I', '# a comment', '',
                   '#!', 'VERSION=1']
    for line_text in shell_lines:
        assert is_shell_script('scripts/bin/some-command', line_text), line_text
    for line_text in other_lines:
        assert not is_shell_script('scripts/bin/some-command', line_text), line_text
    assert is_shell_script('scripts/no-shebang.sh', '')
    assert '#!/usr/bin/bash' not in ALLOWED_SHEBANGS
    assert '#!/usr/bin/env bash\r' not in ALLOWED_SHEBANGS
    return True


def main() -> int:
    test_fns = [
        test_shell_scripts_found,
        test_shell_shebangs_are_allowed_forms,
        test_classifier_sees_shell_forms,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except AssertionError as test_err:
            print(f'FAIL {test_fn.__name__}: {str(test_err)[:2000]}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
