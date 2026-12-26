#!/usr/bin/env python3
"""
tests/test_notification_p_option.py

Checks NotificationManager.check_p_option() in 'toshy_common/notification_manager.py': it
finds out from the help text of 'notify-send' whether the '-p' ('--print-id') flag is there,
and never runs 'notify-send -p' (which fails without a summary on every version, and
showed as an error in logs at every construction).

The 'notify-send' found is a stand-in in a scratch folder that is all of PATH, so the
real one is never found (the stand-in uses shell builtins only). Each stand-in logs its
arguments and prints a help text: one like libnotify 0.8 (with '-p, --print-id'), one like
libnotify 0.7.7 (without it), one that prints nothing and fails, and one that cannot be
started.
With no 'notify-send' at all the answer is False with no call.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261223'

import os
import sys
import shutil
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from toshy_common.notification_manager import NotificationManager

HELP_WITH_PRINT_ID = '''Usage:
  notify-send [OPTION...] <SUMMARY> [BODY] - create a notification

Help Options:
  -?, --help                        Show help options

Application Options:
  -u, --urgency=LEVEL               Specifies the urgency level (low, normal, critical).
  -t, --expire-time=TIME            Specifies the timeout in milliseconds at which to expire the notification.
  -a, --app-name=APP_NAME           Specifies the app name for the icon
  -i, --icon=ICON                   Specifies an icon filename or stock icon to display.
  -c, --category=TYPE[,TYPE...]     Specifies the notification category.
  -e, --transient                   Create a transient notification
  -h, --hint=TYPE:NAME:VALUE        Specifies basic extra data to pass. Valid types are boolean, int, double, string, byte and variant.
  -p, --print-id                    Print the notification ID.
  -r, --replace-id=REPLACE_ID       The ID of the notification to replace.
  -w, --wait                        Wait for the notification to be closed before exiting.
  -A, --action=[NAME=]Text...       Specifies the actions to display to the user.
  -v, --version                     Version of the package.
'''

HELP_WITHOUT_PRINT_ID = '''Usage:
  notify-send [OPTION...] <SUMMARY> [BODY] - create a notification

Help Options:
  -?, --help                        Show help options

Application Options:
  -u, --urgency=LEVEL               Specifies the urgency level (low, normal, critical).
  -t, --expire-time=TIME            Specifies the timeout in milliseconds at which to expire the notification.
  -a, --app-name=APP_NAME           Specifies the app name for the icon
  -i, --icon=ICON[,ICON...]         Specifies an icon filename or stock icon to display.
  -c, --category=TYPE[,TYPE...]     Specifies the notification category.
  -h, --hint=TYPE:NAME:VALUE        Specifies basic extra data to pass. Valid types are int, double, string and byte.
  -v, --version                     Version of the package.
'''

STANDIN_TEMPLATE = '''#!/bin/sh
printf '%s\\n' "$*" >> '{log_path}'
if [ "$1" = "--help" ]; then
    while IFS= read -r help_line; do printf '%s\\n' "$help_line"; done < '{help_path}'
    exit {help_status}
fi
echo "No summary specified." >&2
exit 1
'''


class _Scene:
    """A scratch folder with a stand-in 'notify-send' (or none), alone on PATH."""

    def __init__(self, help_text=None, help_status=0, unstartable=False):
        self.scratch = tempfile.mkdtemp(prefix='toshy-notify-p-option-')
        self.bin_dir = os.path.join(self.scratch, 'bin')
        self.log_path = os.path.join(self.scratch, 'calls.log')
        os.mkdir(self.bin_dir)
        open(self.log_path, 'w').close()
        standin_path = os.path.join(self.bin_dir, 'notify-send')
        if unstartable:
            with open(standin_path, 'w') as standin_file:
                standin_file.write(f'#!{self.scratch}/no-such-interpreter\n')
            os.chmod(standin_path, 0o755)
        elif help_text is not None:
            help_path = os.path.join(self.scratch, 'help.txt')
            with open(help_path, 'w') as help_file:
                help_file.write(help_text)
            with open(standin_path, 'w') as standin_file:
                standin_file.write(STANDIN_TEMPLATE.format(
                    log_path=self.log_path, help_path=help_path, help_status=help_status))
            os.chmod(standin_path, 0o755)

    def check(self):
        """check_p_option() and a construction, with only the scratch folder on PATH."""
        saved_path = os.environ.get('PATH')
        os.environ['PATH'] = self.bin_dir
        try:
            answer = NotificationManager.check_p_option()
            manager = NotificationManager(title='Toshy Test')
        finally:
            if saved_path is None:
                os.environ.pop('PATH', None)
            else:
                os.environ['PATH'] = saved_path
        with open(self.log_path) as log_file:
            calls = log_file.read().splitlines()
        shutil.rmtree(self.scratch)
        return answer, manager.is_p_option_supported, calls


def test_flag_found_in_help_text():
    answer, supported, calls = _Scene(HELP_WITH_PRINT_ID).check()
    assert answer is True and supported is True, (answer, supported)
    assert calls == ['--help', '--help'], calls
    return True


def test_flag_missing_from_help_text():
    answer, supported, calls = _Scene(HELP_WITHOUT_PRINT_ID).check()
    assert answer is False and supported is False, (answer, supported)
    assert calls == ['--help', '--help'], calls
    return True


def test_help_that_fails_or_cannot_start():
    answer, supported, calls = _Scene('', help_status=2).check()
    assert answer is False and supported is False, (answer, supported, calls)
    assert calls == ['--help', '--help'], calls
    answer, supported, calls = _Scene(unstartable=True).check()
    assert answer is False and supported is False, (answer, supported)
    assert calls == [], calls
    return True


def test_no_notify_send():
    answer, supported, calls = _Scene().check()
    assert answer is False and supported is False, (answer, supported)
    assert calls == [], calls
    return True


def main() -> int:
    test_fns = [
        test_flag_found_in_help_text,
        test_flag_missing_from_help_text,
        test_help_that_fails_or_cannot_start,
        test_no_notify_send,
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
