#!/usr/bin/env python3
"""
tests/test_exit_statuses.py

Holds the exit statuses that cross from one program to another equal to their one home,
'toshy_common/exit_statuses.py': the constants and comparisons of the bash scripts (which
cannot import it) and of the start notice (which loads without 'toshy_common'), the numbers
in the systemd units, and the vendored keymapper's own status. Each status has a number of
its own, and one from the range of 'sysexits.h' is used only for its standard meaning. (The
installer's two are held by 'tests/test_runtime_unusable_status.py'.)

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261225'

import os
import re
import sys

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import file_named     # noqa: E402

from toshy_common import env_context, exit_statuses as home     # noqa: E402

UNITS_DIR = 'systemd-user-service-units'
START_COMMANDS = ('scripts/bin/toshy-services-start.sh', 'scripts/bin/toshy-services-restart.sh',
                  'scripts/bin/toshy-systemd-setup.sh', 'scripts/bin/toshy-systemd-setup-debug.sh')
RUNTIME_LAUNCHERS = ('scripts/tshysvc-config', 'scripts/tshysvc-start-notice',
                     'scripts/bin/toshy-cosmic-dbus-service.sh',
                     'scripts/bin/toshy-kwin-dbus-service.sh',
                     'scripts/bin/toshy-polo-dbus-service.sh',
                     'scripts/bin/toshy-wlroots-dbus-service.sh')

# (file, pattern whose group is the number, the status it stands for). Every match counts.
NUMBERS_IN_SCRIPTS = [
    ('scripts/tshysvc-session-check', r'^GAMESCOPE_STATUS=(\d+)', home.GAMESCOPE_EXIT_STATUS),
    ('scripts/tshysvc-session-env', r'^GAMESCOPE_STATUS=(\d+)', home.GAMESCOPE_EXIT_STATUS),
    ('scripts/tshysvc-session-env', r'^SOFT_READY_STATUS=(\d+)', home.GATE_SOFT_READY_EXIT_STATUS),
    ('scripts/tshysvc-session-env', r'^STOPPED_STATUS=(\d+)', home.GATE_STOPPED_EXIT_STATUS),
    ('scripts/toshy-login-kickstart.sh', r'^UNSUPPORTED_ENV_STATUS=(\d+)',
        home.UNSUPPORTED_SESSION_EXIT_STATUS),
    ('scripts/toshy-login-kickstart.sh', r'\$judge_status -eq 1 \|\| \$judge_status -eq (\d+)',
        home.GATE_SOFT_READY_EXIT_STATUS),
    ('scripts/toshy-start-notice.py', r'^RUNTIME_STATUS = (\d+)',
        home.RUNTIME_UNUSABLE_EXIT_STATUS),
    ('scripts/tshysvc-config', r'\$exit_status -eq (\d+)', home.RUNTIME_UNUSABLE_EXIT_STATUS),
] + [
    (path, r'^GAMESCOPE_STATUS=(\d+)', home.GAMESCOPE_EXIT_STATUS) for path in START_COMMANDS
] + [
    (path, r'\$gate_status -ne 1 && \$gate_status -ne (\d+)', home.GATE_SOFT_READY_EXIT_STATUS)
    for path in START_COMMANDS
] + [
    (path, r'^source \S+toshy-runtime-env\.sh" \|\| exit (\d+)', home.RUNTIME_UNUSABLE_EXIT_STATUS)
    for path in RUNTIME_LAUNCHERS
]


def _read(rel_path):
    with open(file_named(rel_path), encoding='utf-8') as text_file:
        return text_file.read()


def test_each_status_is_its_own():
    """No number twice; the two standard ones carry their 'sysexits.h' numbers, Toshy's own lie
    after that range and before the statuses of 'timeout', the shell and systemd."""
    statuses = {name: value for name, value in vars(home).items() if name.endswith('_STATUS')}
    assert len(statuses) >= 6 and len(set(statuses.values())) == len(statuses), statuses
    assert home.TOO_EARLY_EXIT_STATUS == os.EX_TEMPFAIL
    assert home.UNSUPPORTED_SESSION_EXIT_STATUS == os.EX_CONFIG
    standard = {name for name, value in statuses.items() if os.EX_USAGE <= value <= os.EX_CONFIG}
    assert standard == {'TOO_EARLY_EXIT_STATUS', 'UNSUPPORTED_SESSION_EXIT_STATUS'}, standard
    assert all(2 < value < 124 for value in statuses.values()), statuses
    assert env_context.GAMESCOPE_REFUSAL_STATUS == home.UNSUPPORTED_SESSION_EXIT_STATUS
    return True


def test_scripts_use_the_same_numbers():
    for rel_path, pattern, expected in NUMBERS_IN_SCRIPTS:
        numbers = re.findall(pattern, _read(rel_path), re.MULTILINE)
        assert numbers and set(numbers) == {str(expected)}, (rel_path, pattern, numbers, expected)
    return True


def test_units_use_the_same_numbers():
    """Which statuses end a unit's restarts and which are successes. The "too early" status
    must restart, and the gamescope status never reaches systemd: neither is in any unit."""
    no_restart = {'toshy-config.service': {home.UNSUPPORTED_SESSION_EXIT_STATUS,
                                           home.RUNTIME_UNUSABLE_EXIT_STATUS},
                  'toshy-session-env.service': set(), 'toshy-session-monitor.service': set(),
                  'toshy-remote-keys.service': set()}
    unit_names = [name for name in os.listdir(file_named(UNITS_DIR))
                  if name.endswith('.service')]
    assert len(unit_names) >= 8, unit_names
    for unit_name in unit_names:
        found = {'RestartPreventExitStatus': set(), 'SuccessExitStatus': set()}
        for line in _read(f'{UNITS_DIR}/{unit_name}').splitlines():
            key, _, value = line.partition('=')
            if key in found:
                found[key] |= {int(word) for word in value.split()}
        assert found['RestartPreventExitStatus'] == no_restart.get(
            unit_name, {home.RUNTIME_UNUSABLE_EXIT_STATUS}), (unit_name, found)
        assert found['SuccessExitStatus'] == (
            {home.GATE_SOFT_READY_EXIT_STATUS, home.GATE_STOPPED_EXIT_STATUS}
            if unit_name == 'toshy-session-env.service' else set()), (unit_name, found)
    return True


def test_keymapper_status():
    rel_path = 'vendors/xwaykeyz-main/src/xwaykeyz/lib/exit_status.py'
    if not os.path.isfile(file_named(rel_path)):
        print('NOTE: no vendored keymapper in this checkout; not checked')
        return True
    numbers = re.findall(r'^EXIT_UNSUPPORTED_ENVIRONMENT\s*=\s*(\d+)', _read(rel_path),
                         re.MULTILINE)
    assert numbers == [str(home.UNSUPPORTED_SESSION_EXIT_STATUS)], numbers
    return True


def main() -> int:
    tests = [test_each_status_is_its_own, test_scripts_use_the_same_numbers,
             test_units_use_the_same_numbers, test_keymapper_status]
    passed = 0
    for test in tests:
        try:
            passed += bool(test())
            print(f'PASS  {test.__name__}')
        except AssertionError as failure:
            print(f'FAIL  {test.__name__}: {failure}')
    print(f'{passed} of {len(tests)} passed')
    return 0 if passed == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
