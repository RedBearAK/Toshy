#!/usr/bin/env python3
"""
tests/test_start_notice_journal_quiet.py

Checks Service.journal_has() in 'scripts/toshy-start-notice.py' against an older journalctl
(systemd 239 is one) that prints '-- No entries --' on stdout when nothing matches, unless
it is given '-q'. Without '-q' that line read as an entry of the keymapper process, so the
judge could take a process with no journal entries for one that had logged.

run_tool() of the loaded script is replaced by a stand-in that answers from a small journal
the way such a journalctl does, and records the arguments. Nothing is started.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261223'

import os
import sys
import importlib.util

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

NOTICE_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-start-notice.py')

# Entries by pid: one with several lines, one with a single line, two with none.
JOURNAL = {
    '4127': ['Grabbing devices', 'Ready to process input.', 'Grabbing devices'],
    '881': ['(II) Starting'],
    '30512': [],
    '77': [],
}


def _load_notice():
    spec = importlib.util.spec_from_file_location('toshy_start_notice_quiet_test', NOTICE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _old_journalctl(calls):
    """A run_tool() stand-in that answers like a journalctl of systemd 239."""
    def run_tool(args, *more_args, **kwargs):
        calls.append(list(args))
        assert args[0] == 'journalctl', args
        pid = message = None
        for arg in args[1:]:
            if arg.startswith('_PID='):
                pid = arg[len('_PID='):]
            elif arg.startswith('MESSAGE='):
                message = arg[len('MESSAGE='):]
        lines = JOURNAL.get(pid, [])
        if message is not None:
            lines = [line for line in lines if line == message]
        if not lines and '-q' not in args and '--quiet' not in args:
            return 0, '-- No entries --\n'
        return 0, ''.join(line + '\n' for line in lines)
    return run_tool


def test_no_entries_line_is_not_an_entry():
    notice = _load_notice()
    calls = []
    notice.run_tool = _old_journalctl(calls)
    cases = [
        ('4127', None, True),
        ('30512', None, False),
        ('881', None, True),
        ('77', None, False),
        ('4127', 'Ready to process input.', True),
        ('881', 'Ready to process input.', False),
        ('30512', 'Ready to process input.', False),
    ]
    for pid, message, expected in cases:
        answer = notice.Service.journal_has(None, pid, message)
        assert answer is expected, (pid, message, answer, calls[-1])
    assert len(calls) == len(cases), calls
    return True


def main() -> int:
    test_fns = [
        test_no_entries_line_is_not_an_entry,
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
