#!/usr/bin/env python3
"""
tests/test_service_monitor_states.py

The ServiceMonitor of 'toshy_common/monitoring.py' on a stand-in systemd: a service that is
stopped and disabled when the monitor starts (not in systemd's memory, so GetUnit fails) is
reported as inactive, and its later start is followed. A failed service and one that is not
installed are 'Unknown'. A change of whether the services start at login is reported too.
"""
__version__ = '20261226'

import os
import ast
import sys
import types
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402 (puts Toshy's folders on sys.path)

from toshy_common import monitoring     # noqa: E402


SERVICES = ('toshy-config.service', 'toshy-session-monitor.service')


class _BusError(Exception):
    pass


class _Systemd:
    """Answers as systemd 262 does. 'units': name -> (ActiveState, LoadState)"""

    def __init__(self):
        self.units = {}
        self.unit_files = dict.fromkeys(SERVICES, 'enabled')

    def GetUnitFileState(self, name):
        if self.unit_files[name] is None:
            raise _BusError(f'Unit file {name} does not exist.')
        return self.unit_files[name]

    def LoadUnit(self, name):
        return f'/unit/{name}'

    def GetUnit(self, name):
        active_state, _load_state = self.units[name]
        if active_state == 'inactive':
            raise _BusError(f'Unit {name} not loaded.')
        return f'/unit/{name}'


def _reports(steps, unit_file_steps=()):
    """What the monitor reports while systemd goes through 'steps', one (config state, session
    monitor state) for each round of the monitor's loop. 'unit_file_steps' are the states of the
    two unit files in the same rounds, None for a missing one; without them both stay enabled."""
    systemd, reports, rounds = _Systemd(), [], iter(steps)
    unit_file_rounds = iter(unit_file_steps)
    monitor = monitoring.ServiceMonitor(lambda *statuses: reports.append(statuses))

    def next_round(_seconds):
        states = next(rounds, None)
        if states is None:
            monitor.stop_monitoring = True
            return
        systemd.unit_files.update(zip(SERVICES, next(unit_file_rounds, ())))
        for name, state in zip(SERVICES, states):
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


ACTIVE, ENABLED, DISABLED = ('active', 'active'), ('enabled', 'enabled'), ('disabled', 'disabled')


def test_autostart_alone_gives_one_report_for_each_switch():
    # A switch writes the units one after the other, so a round can see it half done
    assert _reports([ACTIVE] * 9, [ENABLED, ENABLED, ('disabled', 'enabled'), DISABLED, DISABLED,
                                   ('disabled', 'enabled'), ENABLED, ENABLED, ENABLED]) == [
        ('Active', 'Active')] * 3, 'at the start, switched off, switched on'


def test_unchanged_autostart_is_not_reported_again():
    assert _reports([ACTIVE] * 4, [DISABLED] * 4) == [('Active', 'Active')]


def test_units_missing_during_an_update_do_not_end_the_monitor():
    missing, not_found = (None, None), (('inactive', 'not-found'),) * 2
    assert _reports([ACTIVE, not_found, not_found, ACTIVE, ACTIVE],
                    [ENABLED, missing, ('enabled', None), ('enabled', None), ENABLED]) == [
        ('Active', 'Active'), ('Unknown', 'Unknown'), ('Active', 'Active'), ('Active', 'Active')]


@pytest.mark.parametrize('switched_off', ['disabled\nenabled\n', 'enabled\ndisabled\n', 'enabled\n', '',
                                          OSError('no more processes')])
def test_autostart_is_reported_without_dbus_too(switched_off):
    """The fallback runs 'systemctl'. 'is-enabled' prints a line for each unit file it finds."""
    commands, reports = [], []
    switched_on = 'enabled\nenabled\n'
    answers = iter([switched_on, switched_on, switched_off, switched_off, switched_on])
    monitor = monitoring.ServiceMonitor(lambda *statuses: reports.append(statuses))
    rounds = iter(range(5))

    def next_round(_seconds):
        monitor.stop_monitoring = next(rounds, None) is None

    def run(command, **_options):
        commands.append(command)
        if 'is-active' in command:
            return types.SimpleNamespace(stdout='active\n')
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return types.SimpleNamespace(stdout=answer)

    saved = monitoring.dbus, monitoring.time, monitoring.subprocess
    monitoring.dbus = None
    monitoring.time = types.SimpleNamespace(sleep=next_round)
    monitoring.subprocess = types.SimpleNamespace(run=run, TimeoutExpired=saved[2].TimeoutExpired)
    try:
        monitor._monitor_loop()
    finally:
        monitoring.dbus, monitoring.time, monitoring.subprocess = saved
    assert reports == [('Active', 'Active')] * 3, 'at the start, switched off, switched on'
    assert ['systemctl', '--user', 'is-enabled', *SERVICES] in commands


def _terminal_menu_source():
    menu_path = os.path.join(shipped_paths.SHIPPED_DIR, 'toshy_common', 'terminal_menu', 'tmenu_main.py')
    with open(menu_path, encoding='utf-8') as source_file:
        return menu_path, ast.parse(source_file.read(), menu_path)


def test_debug_lines_do_not_land_on_the_terminal_menu():
    """'env_context.py' switches them on when it is imported, so this has to come after it."""
    _menu_path, tree = _terminal_menu_source()
    imports = [node.lineno for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))]
    switched_off = [node.lineno for node in tree.body if isinstance(node, ast.Assign)
                    and ast.dump(node) == ast.dump(ast.parse('logger.VERBOSE = False').body[0])]
    assert len(switched_off) == 1 and switched_off[0] > max(imports)


def test_terminal_menu_does_not_redraw_for_autostart():
    menu_path, tree = _terminal_menu_source()
    found = [node for node in ast.walk(tree)
             if isinstance(node, ast.FunctionDef) and node.name == 'on_service_status_changed']
    scope = {}
    exec(compile(ast.Module(body=found, type_ignores=[]), menu_path, 'exec'), scope)
    menu = types.SimpleNamespace(config_status='Unknown', sessmon_status='Unknown', woken=0)

    def wake():
        menu.woken += 1
    menu.wake_main_loop = wake
    for statuses in (('Active', 'Active'), ('Active', 'Active'), ('Active', 'Inactive')):
        scope['on_service_status_changed'](menu, *statuses)
    assert menu.woken == 2 and (menu.config_status, menu.sessmon_status) == ('Active', 'Inactive')


# End of file #
