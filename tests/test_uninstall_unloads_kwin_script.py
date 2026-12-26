#!/usr/bin/env python3
"""
tests/test_uninstall_unloads_kwin_script.py

The uninstall has the running KWin drop the KWin script that the KWin D-Bus service loaded by
path, under both names the service uses, after the service was stopped, on KDE and on any other
desktop with 'kwin_wayland' as its window manager (LXQt). Runs the installer's
uninstall_toshy() in the scratch system of 'tests/test_uninstall_again.py', with stand-in tools.
"""
__version__ = '20261226'

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402
from tests.test_uninstall_again import ScratchSystem, _clean_run_lines, run_uninstall

sys.path.insert(0, os.path.join(SHIPPED_DIR, 'kwin-dbus-service'))
from toshy_kwin_script_loader import INSTALLED_NAME, SECOND_NAME     # noqa: E402


def service_stops(calls):
    """Where 'calls' has the installer's own stop of the service (the stop scripts are other
    commands)."""
    return [index for index, line in enumerate(calls)
            if line.startswith(f'pkill -u {os.getuid()} -f ')
            and line.endswith(r'kwin-dbus-service/toshy_kwin_dbus_service\.py$')]


@pytest.mark.parametrize('desktop_env', ['kde', 'lxqt'])
@pytest.mark.parametrize('kwin_answers', [True, False])
def test_uninstall_unloads_both_names_after_the_service_was_stopped(kwin_answers, desktop_env):
    system = ScratchSystem()
    try:
        system.install()
        if not kwin_answers:
            with open(os.path.join(system.bin, 'gdbus'), 'a+') as standin_file:
                standin_file.seek(0)
                text = standin_file.read().replace('exit 0', 'exit 1')
                standin_file.truncate(0)
                standin_file.write(text)
        output, errors, exit_code, crash = run_uninstall(system, desktop_env)
        _clean_run_lines(output, errors, exit_code, crash)
        calls = system.calls()
        unloads = [line for line in calls if line.startswith('gdbus ')]
        names = [line.split()[-1] for line in unloads]
        assert names == ([INSTALLED_NAME, SECOND_NAME] if kwin_answers else [INSTALLED_NAME]), calls
        assert all('--dest org.kde.KWin ' in line and '.unloadScript ' in line for line in unloads)
        stops = service_stops(calls)
        assert len(stops) == 1 and stops[0] < calls.index(unloads[0]), calls
        assert ('stays loaded until the next login' in output) == (not kwin_answers), output
        assert ('Unloaded the Toshy KWin script from KWin' in output) == kwin_answers, output
    finally:
        system.close()


@pytest.mark.parametrize('desktop_env, window_mgr, stopped', [
    ('kde', 'kwin_x11', True), ('lxqt', 'labwc', False), ('gnome', 'mutter', False)])
def test_uninstall_without_a_kwin_wayland_unloads_nothing(desktop_env, window_mgr, stopped):
    system = ScratchSystem()
    try:
        system.install()
        output, errors, exit_code, crash = run_uninstall(system, desktop_env, window_mgr)
        _clean_run_lines(output, errors, exit_code, crash)
        calls = system.calls()
        assert not [line for line in calls if line.startswith('gdbus ')], calls
        assert bool(service_stops(calls)) == stopped, calls
    finally:
        system.close()

# End of file #
