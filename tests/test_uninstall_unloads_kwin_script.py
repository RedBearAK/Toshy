#!/usr/bin/env python3
"""
tests/test_uninstall_unloads_kwin_script.py

The uninstall has the running KWin drop the KWin script that the KWin D-Bus service loaded by
path, under both names the service uses, after the service was stopped. Runs the installer's
uninstall_toshy() in the scratch system of 'tests/test_uninstall_again.py', with stand-in tools.
"""
__version__ = '20261224'

import os
import sys

import pytest

from tests.test_uninstall_again import ScratchSystem, _clean_run_lines, run_uninstall

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'kwin-dbus-service'))
from toshy_kwin_script_loader import INSTALLED_NAME, SECOND_NAME     # noqa: E402


@pytest.mark.parametrize('kwin_answers', [True, False])
def test_uninstall_unloads_both_names_after_the_service_was_stopped(kwin_answers):
    system = ScratchSystem()
    try:
        system.install()
        if not kwin_answers:
            with open(os.path.join(system.bin, 'gdbus'), 'a+') as standin_file:
                standin_file.seek(0)
                text = standin_file.read().replace('exit 0', 'exit 1')
                standin_file.truncate(0)
                standin_file.write(text)
        output, errors, exit_code, crash = run_uninstall(system)
        _clean_run_lines(output, errors, exit_code, crash)
        calls = system.calls()
        unloads = [line for line in calls if line.startswith('gdbus ')]
        names = [line.split()[-1] for line in unloads]
        assert names == ([INSTALLED_NAME, SECOND_NAME] if kwin_answers else [INSTALLED_NAME]), calls
        assert all('--dest org.kde.KWin ' in line and '.unloadScript ' in line for line in unloads)
        stops = [index for index, line in enumerate(calls) if 'toshy_kwin_dbus_service' in line]
        assert stops and stops[-1] < calls.index(unloads[0]), calls
        assert ('stays loaded until the next login' in output) == (not kwin_answers), output
        assert ('Unloaded the Toshy KWin script from KWin' in output) == kwin_answers, output
    finally:
        system.close()

# End of file #
