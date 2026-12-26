#!/usr/bin/env python3
"""
tests/test_stop_order_monitor_first.py

The order of the stops in 'toshy-services-stop' and 'toshy-systemd-remove': the session
monitor first, the session environment gate last. The monitor restarts the window context
companions and the config service (without waiting) when the session it stopped them for turns
active again; a monitor still running while they are stopped could start them again, and the
gate's stop at the end would release starts queued behind it, so units would run after
"stopped". 'toshy-services-restart' already stops the monitor first.

Both scripts run whole against the stand-in 'systemctl' of 'tests/session_env_standins.py' in
a world of the test's own (its HOME, its runtime folder), which records each call.
"""
__version__ = '20261224'

import os
import sys
import subprocess

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

from tests.session_env_standins import GateWorld, step
from tests.test_session_env_consumers import _command_world, _run_command

BIN_DIR = os.path.join(SHIPPED_DIR, 'scripts', 'bin')
MONITOR_UNIT = 'toshy-session-monitor.service'
GATE_UNIT = 'toshy-session-env.service'
OTHER_UNITS = ('toshy-cosmic-dbus.service', 'toshy-polo-dbus.service', 'toshy-kwin-dbus.service',
               'toshy-wlroots-dbus.service', 'toshy-config.service', 'toshy-start-notice.service')


def _stops(calls):
    return [call[1] for call in calls if call[:1] == ['stop'] and len(call) > 1]


def test_stop_command_stops_the_monitor_first():
    """toshy-services-stop: the monitor's stop is the first call that stops anything, the
    gate's the last, and the companions, the config and the start notice are stopped between
    them."""
    with GateWorld([step(0, [])]) as world:
        _command_world(world)
        proc, calls = _run_command(world, 'toshy-services-stop.sh')
    stops = _stops(calls)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert stops[0] == MONITOR_UNIT and stops[-1] == GATE_UNIT, stops
    assert sorted(stops[1:-1]) == sorted(OTHER_UNITS), stops
    first_change = [call for call in calls if call[:1] in (['stop'], ['start'], ['restart'])]
    assert first_change[0] == ['stop', MONITOR_UNIT], first_change


def test_remove_script_stops_the_monitor_first():
    """toshy-systemd-remove: with every unit file present, the monitor is stopped before the
    other units, and the gate after them all."""
    with GateWorld([step(0, [])]) as world:
        _command_world(world)
        unit_dir = world.path('home', '.config', 'systemd', 'user')
        os.makedirs(unit_dir)
        for unit in (MONITOR_UNIT, GATE_UNIT) + OTHER_UNITS:
            with open(os.path.join(unit_dir, unit), 'w', encoding='utf-8') as unit_file:
                unit_file.write('[Unit]\n')
        env = world.env(clock=False)
        env['USER'] = 'toshy-test-user'
        proc = subprocess.run(['bash', os.path.join(BIN_DIR, 'toshy-systemd-remove.sh')],
                              env=env, capture_output=True, text=True, timeout=120,
                              stdin=subprocess.DEVNULL)
        calls = world.calls()
    stops = _stops(calls)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert stops[0] == MONITOR_UNIT and stops[-1] == GATE_UNIT, stops
    assert sorted(stops[1:-1]) == sorted(OTHER_UNITS), stops

# End of file #
