#!/usr/bin/env python3
"""
tests/test_uninstall_user_manager_reload.py

The end of the uninstall on the systemd route ('uninstall_toshy()' in 'setup_toshy.py', run as
in 'tests/test_uninstall_again.py' against a scratch home with stand-in tools):

  - the user manager is reloaded ('systemctl --user daemon-reload') after every Toshy autostart
    entry is gone, so the units its autostart generator made from them go away too (the remove
    script's own reload comes before the uninstall removes those entries);
  - the remove script resets the failed state of the gate and of the other units it removes
    after its reload, each on its own call, so a unit that ended failed is not left behind as
    'not-found failed';
  - a reload that fails is one line, and the uninstall goes on to its end.
"""
__version__ = '20261223'

import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from tests.test_uninstall_again import ScratchSystem, run_uninstall, _clean_run_lines

GATE_UNIT = 'toshy-session-env.service'
KICKSTART_ENTRY = 'Toshy_Systemd_Service_Kickstart.desktop'

# A 'systemctl' that logs each call with the Toshy autostart entries there at that moment.
# 'daemon-reload' exits with the status in the file 'reload-status' beside the log, if any.
SYSTEMCTL_STANDIN = '''#!/bin/sh
entries="$(ls "$HOME/.config/autostart" 2>/dev/null | grep '^Toshy_' | tr '\\n' ' ')"
printf '%s\\n' "systemctl $* | autostart: ${{entries}}" >> "{log}"
if [ "$2" = "daemon-reload" ] && [ -f "{status}" ]; then
    exit "$(cat "{status}")"
fi
exit 0
'''


def _system(reload_status=None):
    system = ScratchSystem()
    status_path = os.path.join(system.root, 'standin-bin', 'reload-status')
    with open(os.path.join(system.bin, 'systemctl'), 'w') as standin_file:
        standin_file.write(SYSTEMCTL_STANDIN.format(log=system.log, status=status_path))
    if reload_status is not None:
        with open(status_path, 'w') as status_file:
            status_file.write(f'{reload_status}\n')
    system.install()
    for name in (KICKSTART_ENTRY, 'Toshy_Import_Vars.desktop'):
        with open(os.path.join(system.autostart, name), 'w') as entry_file:
            entry_file.write('[Desktop Entry]\n')
    return system


def _systemctl_calls(system):
    return [line for line in system.calls() if line.startswith('systemctl ')]


def test_reload_after_the_autostart_entries_are_gone():
    system = _system()
    try:
        output, errors, exit_code, crash = run_uninstall(system)
        _clean_run_lines(output, errors, exit_code, crash)
        calls = _systemctl_calls(system)
        reloads = [index for index, line in enumerate(calls)
                   if line.startswith('systemctl --user daemon-reload |')]
        assert len(reloads) >= 2, calls
        assert calls[reloads[-1]].endswith('| autostart: '), calls[reloads[-1]]
        # The remove script's reload came while the kickstart entry was still there.
        assert KICKSTART_ENTRY in calls[reloads[0]], calls[reloads[0]]
        assert 'Could not reload the systemd user manager' not in output, output
        assert not [name for name in os.listdir(system.autostart) if name.startswith('Toshy_')]
    finally:
        system.close()


def test_remove_script_resets_failed_units_after_its_reload():
    system = _system()
    try:
        output, errors, exit_code, crash = run_uninstall(system)
        _clean_run_lines(output, errors, exit_code, crash)
        calls = [line.split(' | ')[0] for line in _systemctl_calls(system)]
        first_reload = calls.index('systemctl --user daemon-reload')
        resets = [line for line in calls[first_reload:]
                  if line.startswith('systemctl --user reset-failed ')]
        reset_units = [line.split()[-1] for line in resets]
        assert GATE_UNIT in reset_units, calls
        assert 'toshy-config.service' in reset_units, reset_units
        assert 'toshy-start-notice.service' in reset_units, reset_units
        assert all(len(line.split()) == 4 for line in resets), resets
    finally:
        system.close()


def test_a_failed_reload_is_one_line():
    system = _system(reload_status=1)
    try:
        output, errors, exit_code, crash = run_uninstall(system)
        _clean_run_lines(output, errors, exit_code, crash)
        lines = [line for line in output.splitlines()
                 if 'Could not reload the systemd user manager' in line]
        assert len(lines) == 1 and '(exit status 1)' in lines[0], output
        assert 'Toshy uninstall complete' in output, output
    finally:
        system.close()

# End of file #
