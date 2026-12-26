#!/usr/bin/env python3
"""
tests/test_config_unit_environment.py

The config service unit runs the keymapper with unbuffered Python output
('Environment=PYTHONUNBUFFERED=1'), so its log lines reach the journal as they are printed
instead of when the process exits.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261222'

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

CONFIG_UNIT = os.path.join(SHIPPED_DIR, 'systemd-user-service-units', 'toshy-config.service')


def _service_lines(unit_path):
    """The lines of the unit's [Service] section, comments left out."""
    section = ''
    lines = []
    with open(unit_path, encoding='utf-8') as unit_file:
        for raw_line in unit_file:
            line = raw_line.strip()
            if line.startswith('[') and line.endswith(']'):
                section = line
            elif section == '[Service]' and line and not line.startswith('#'):
                lines.append(line)
    return lines


def test_config_unit_is_unbuffered():
    """Exactly one 'Environment=PYTHONUNBUFFERED=1' line in [Service], next to the 'TERM'
    one, and no other line setting the variable."""
    service_lines = _service_lines(CONFIG_UNIT)
    assert service_lines.count('Environment=PYTHONUNBUFFERED=1') == 1, service_lines
    assert 'Environment=TERM=xterm' in service_lines, service_lines
    setters = [line for line in service_lines if 'PYTHONUNBUFFERED' in line]
    assert setters == ['Environment=PYTHONUNBUFFERED=1'], setters
    return True


def main() -> int:
    test_fns = [test_config_unit_is_unbuffered]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'{passed_cnt}/{len(results_lst)} tests passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
