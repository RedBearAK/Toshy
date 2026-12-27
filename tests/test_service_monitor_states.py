#!/usr/bin/env python3
"""
tests/test_service_monitor_states.py

The ServiceMonitor of 'toshy_common/monitoring.py' on a stand-in systemd: a service that is
stopped and disabled when the monitor starts (not in systemd's memory, so GetUnit fails) is
reported as inactive, and its later start is followed. A failed service and one that is not
installed are 'Unknown'.
"""
__version__ = '20261226'

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from toshy_common import monitoring     # noqa: E402


class _BusError(Exception):
    pass


class _Systemd:
    """Answers as systemd 262 does. 'units': name -> (ActiveState, LoadState)"""

    def __init__(self):
        self.units = {}

    def LoadUnit(self, name):
        return f'/unit/{name}'

    def GetUnit(self, name):
        active_state, _load_state = self.units[name]
        if active_state == 'inactive':
            raise _BusError(f'Unit {name} not loaded.')
        return f'/unit/{name}'


def _reports(steps):
    """What the monitor reports while systemd goes through 'steps', one (config state, session
    monitor state) for each round of the monitor's loop"""
    systemd, reports, rounds = _Systemd(), [], iter(steps)
    monitor = monitoring.ServiceMonitor(lambda *statuses: reports.append(statuses))

    def next_round(_seconds):
        states = next(rounds, None)
        if states is None:
            monitor.stop_monitoring = True
            return
        for name, state in zip(('toshy-config.service', 'toshy-session-monitor.service'), states):
            systemd.units[name] = state if isinstance(state, tuple) else (state, 'loaded')

    def interface(target, name):
        if name == 'org.freedesktop.systemd1.Manager':
            return systemd
        unit = target.rsplit('/', 1)[1]
        return types.SimpleNamespace(
            Get=lambda _iface, prop: systemd.units[unit][('ActiveState', 'LoadState').index(prop)])

    saved = monitoring.dbus, monitoring.time
    monitoring.dbus = types.SimpleNamespace(
        SessionBus=lambda: types.SimpleNamespace(get_object=lambda _name, path: path),
        Interface=interface, exceptions=types.SimpleNamespace(DBusException=_BusError))
    monitoring.time = types.SimpleNamespace(sleep=next_round)
    try:
        monitor._monitor_loop()
    finally:
        monitoring.dbus, monitoring.time = saved
    return reports


def test_stopped_and_disabled_at_the_start_then_started():
    assert _reports([('inactive', 'inactive'), ('inactive', 'inactive'), ('activating', 'inactive'),
                     ('active', 'active'), ('inactive', 'active')]) == [
        ('Inactive', 'Inactive'), ('Unknown', 'Inactive'), ('Active', 'Active'), ('Inactive', 'Active')]


def test_failed_and_missing_services_are_not_inactive():
    missing = ('inactive', 'not-found')
    assert _reports([('failed', 'inactive'), (missing, missing), ('inactive', ('inactive', 'masked'))]) == [
        ('Unknown', 'Inactive'), ('Unknown', 'Unknown'), ('Inactive', 'Inactive')]


# End of file #
