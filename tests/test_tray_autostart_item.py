#!/usr/bin/env python3
"""
tests/test_tray_autostart_item.py

The tray menu's "Autostart Toshy" item. With systemd it follows whether the units are enabled, read
at each report of the service monitor: an update disables them and enables them again while the tray
runs. Without systemd it follows the stored preference. Following never switches anything, and a
switch the user makes meanwhile stays as it is shown.

The two other items of its submenu follow their preferences, with the barebones config too, whose menu
has fewer items: all of them follow, and nothing that this menu does not have is asked for.

The items' functions and statements and main() are taken from 'toshy_tray.py' and run on stand-ins,
with the real 'autostart_manager' on a fake 'systemctl'.
"""
__version__ = '20261228'

import os
import ast
import sys
import types
import threading
import subprocess

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, file_named     # noqa: E402

from toshy_common import autostart_manager      # noqa: E402

TRAY_PATH = os.path.join(SHIPPED_DIR, 'toshy_tray.py')
CONFIG, SESSMON = 'toshy-config.service', 'toshy-session-monitor.service'
FUNCTIONS = {'main', 'show_autostart_toshy', 'load_autostart_services_state', 'load_autostart_config_setting',
             'fn_toggle_toshy_svcs_autostart', 'fn_save_autostart_config_setting',
             'load_autoload_tray_icon_setting', 'fn_save_autoload_tray_icon_setting',
             'load_start_splash_setting', 'fn_save_start_splash_setting',
             'for_user_changes', 'set_item_active_thread_safe'}
MADE = {'toshy_svc_config_unit_enabled', 'toshy_svc_sessmon_unit_enabled', 'autostart_toshy_switches',
        'autostart_toshy_item', 'autoload_tray_icon_item', 'start_splash_item'}


class _CheckItem:
    """A check menu item: a change of its state calls the handlers that are not blocked"""

    def __init__(self, label=None):
        self.active, self.handlers, self.blocked, self.thread_names = False, [], [], set()

    def connect(self, _signal, handler):
        self.handlers.append(handler)

    def handler_block_by_func(self, handler):
        assert handler in self.handlers
        self.blocked.append(handler)

    def handler_unblock_by_func(self, handler):
        self.blocked.remove(handler)

    def get_active(self):
        return self.active

    def set_active(self, state):
        self.thread_names.add(threading.current_thread().name)
        if state != self.active:
            self.active = state
            for handler in self.handlers:
                if handler not in self.blocked:
                    handler(self)


class _Tray:
    def __init__(self, monkeypatch, enabled=(CONFIG, SESSMON), systemd=True, preference=True, barebones=False):
        self.enabled, self.queue, self.commands, self.saves = set(enabled), [], [], []
        self.while_reading = self.while_switching = lambda: None
        self.read_threads = set()
        monkeypatch.setattr(autostart_manager, 'shutil', types.SimpleNamespace(which=lambda name: f'/usr/bin/{name}'))
        monkeypatch.setattr(autostart_manager, 'subprocess', types.SimpleNamespace(
            run=self.systemctl, CalledProcessError=subprocess.CalledProcessError))
        monkeypatch.setattr(autostart_manager, 'set_config_autostart',
                            lambda state, runtime: self.commands.append(('entry', state)))
        monkeypatch.setattr(autostart_manager, 'set_tray_icon_autostart',
                            lambda state, runtime: self.commands.append(('tray entry', state)))
        with open(TRAY_PATH, encoding='utf-8') as tray_file:
            tree = ast.parse(tray_file.read(), TRAY_PATH)
        # The statements that make the items. The menu they go into takes anything.
        picked = [node for node in tree.body
                  if (isinstance(node, ast.FunctionDef) and node.name in FUNCTIONS)
                  or (isinstance(node, (ast.Assign, ast.Expr, ast.If)) and MADE & {
                      part.id for part in ast.walk(node) if isinstance(part, ast.Name)})]
        nothing = lambda *args, **kwargs: None      # noqa: E731
        self.cnfg = types.SimpleNamespace(autostart_config_nonsystemd=preference, autoload_tray_icon=True,
                                          start_splash=True, load_settings=nothing,
                                          save_settings=lambda: self.saves.append('saved'))
        self.scope = {
            'os': os, 'cnfg': self.cnfg, 'autostart_manager': autostart_manager, 'debug': nothing,
            'runtime': types.SimpleNamespace(is_systemd=systemd, barebones_config=barebones),
            'autostart_submenu': types.SimpleNamespace(append=nothing),
            'threading': threading, 'showing_a_setting': False,
            'tray_gets_status': systemd, 'shutil': types.SimpleNamespace(which=lambda name: name),
            'time': types.SimpleNamespace(sleep=nothing),
            'subprocess': types.SimpleNamespace(run=nothing, CalledProcessError=subprocess.CalledProcessError),
            'Gtk': types.SimpleNamespace(CheckMenuItem=_CheckItem),
            'GLib': types.SimpleNamespace(idle_add=lambda *call: self.queue.append(call),
                                          MainLoop=lambda: types.SimpleNamespace(run=nothing)),
            'service_manager': types.SimpleNamespace(enable_services=lambda: self.switch(True),
                                                     disable_services=lambda: self.switch(False)),
            'TOSHY_PART': 'tray', 'TOSHY_PART_NAME': 'Tray',
            'ProcessManager': lambda *args: types.SimpleNamespace(initialize=nothing),
            'SettingsMonitor': lambda _cnfg, callback: self.monitor('settings', callback),
            'ServiceMonitor': lambda callback: self.monitor('services', callback),
            'toshy_config_status_item': types.SimpleNamespace(set_label=nothing),
            'session_monitor_status_item': types.SimpleNamespace(set_label=nothing),
        }
        exec(compile(ast.Module(body=picked, type_ignores=[]), TRAY_PATH, 'exec'), self.scope)
        # A function that the barebones menu lacks is missing here too: asking for it fails
        in_every_menu = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
        main_code = self.scope['main'].__code__
        used_names = set(main_code.co_names).union(
            *(constant.co_names for constant in main_code.co_consts if hasattr(constant, 'co_names')))
        for name in used_names:
            if name.startswith(('load_', 'update_')) and (name in in_every_menu or not barebones):
                self.scope.setdefault(name, nothing)
        self.item = self.scope['autostart_toshy_item']
        self.scope['main']()

    def monitor(self, name, callback):
        setattr(self, f'on_{name}_changed', callback)
        return types.SimpleNamespace(start_monitoring=lambda: None)

    def systemctl(self, cmd_lst, **_kwargs):
        assert cmd_lst[:3] == ['systemctl', '--user', 'is-enabled'], cmd_lst
        self.read_threads.add(threading.current_thread().name)
        enabled = cmd_lst[3] in self.enabled
        if cmd_lst[3] == SESSMON:
            self.while_reading()
        if not enabled:
            raise subprocess.CalledProcessError(1, cmd_lst)

    def switch(self, state):
        self.commands.append(('units', state))
        self.while_switching()
        self.enabled = {CONFIG, SESSMON} if state else set()

    def report(self, config, sessmon, run_queue=True):
        """A report of the service monitor, from a thread of its own as in the tray"""
        thread = threading.Thread(target=self.on_services_changed, args=(config, sessmon), name='monitor')
        thread.start()
        thread.join(10)
        assert not thread.is_alive()
        if run_queue:
            self.run_queue()

    def run_queue(self):
        while self.queue:
            function, *args = self.queue.pop(0)
            assert not function(*args), function


def test_item_follows_the_units_through_an_update(monkeypatch):
    tray = _Tray(monkeypatch, enabled=[])       # started while the units are gone
    assert tray.item.active is False
    tray.read_threads.clear()
    tray.item.thread_names.clear()
    for enabled, states, shown in (
            ([], ('Unknown', 'Unknown'), False), ([CONFIG], ('Active', 'Inactive'), False),
            ([CONFIG, SESSMON], ('Active', 'Active'), True), ([SESSMON], ('Unknown', 'Active'), False),
            ([], ('Inactive', 'Inactive'), False), ([CONFIG, SESSMON], ('Unknown', 'Active'), True)):
        tray.enabled = set(enabled)
        tray.report(*states)
        assert tray.item.active is shown, (enabled, states)
    assert tray.commands == [] and tray.item.blocked == []
    assert tray.read_threads == {'monitor'}, "'systemctl' kept the menu waiting"
    assert tray.item.thread_names == {threading.current_thread().name}, 'GTK used outside the main thread'


def test_first_report_corrects_the_item(monkeypatch):
    tray = _Tray(monkeypatch, enabled=[SESSMON])
    tray.enabled.add(CONFIG)
    tray.report('Active', 'Active')
    assert tray.item.active is True and tray.commands == []


def test_the_user_can_still_switch(monkeypatch):
    tray = _Tray(monkeypatch)
    for state in (False, True, False):
        tray.item.set_active(state)
        tray.report('Active', 'Active')
        assert tray.item.active is state
    assert tray.commands == [('units', False), ('units', True), ('units', False)]


@pytest.mark.parametrize('moment', ['read', 'before the switch', 'during the switch'])
def test_a_switch_at_that_moment_is_not_undone(monkeypatch, moment):
    for chosen in (False, True):
        tray = _Tray(monkeypatch, enabled=[] if chosen else [CONFIG, SESSMON])
        if moment == 'read':                    # between the read and its display
            tray.report('Active', 'Active', run_queue=False)
            tray.item.set_active(chosen)
        elif moment == 'before the switch':     # the read is still going on
            tray.while_reading = lambda: (setattr(tray, 'while_reading', lambda: None),
                                          tray.item.set_active(chosen))
            tray.enabled |= {CONFIG}            # so that both units are asked about
            tray.report('Active', 'Active', run_queue=False)
        else:                                   # the units are not switched yet
            tray.while_switching = lambda: tray.report('Active', 'Active', run_queue=False)
            tray.item.set_active(chosen)
        tray.run_queue()
        assert tray.item.active is chosen, chosen
        assert tray.commands == [('units', chosen)], tray.commands


def test_a_failed_read_leaves_the_item_and_the_monitor_alone(monkeypatch):
    tray = _Tray(monkeypatch)

    def no_process():
        raise BlockingIOError(11, 'Resource temporarily unavailable')
    tray.while_reading = no_process
    tray.on_services_changed('Inactive', 'Inactive')        # an exception would end the monitor's thread
    tray.run_queue()
    assert tray.item.active is True


def test_item_follows_the_preference_without_systemd(monkeypatch):
    tray = _Tray(monkeypatch, systemd=False, preference=False)
    for value in (True, False, False, True):
        tray.cnfg.autostart_config_nonsystemd = value       # by another program
        tray.on_settings_changed()
        tray.run_queue()
        assert tray.item.active is value
    assert tray.commands == [] and tray.saves == []
    tray.item.set_active(False)
    assert tray.commands == [('entry', False)] and tray.saves == ['saved']
    assert tray.cnfg.autostart_config_nonsystemd is False and tray.item.blocked == []


@pytest.mark.parametrize('systemd', [True, False])
@pytest.mark.parametrize('barebones', [False, True])
def test_submenu_follows_the_preferences_with_each_config(monkeypatch, barebones, systemd):
    tray = _Tray(monkeypatch, systemd=systemd, barebones=barebones)
    items = [tray.scope['autoload_tray_icon_item'], tray.scope['start_splash_item']]
    names = ['autoload_tray_icon', 'start_splash']
    if not systemd:
        items.append(tray.item)
        names.append('autostart_config_nonsystemd')
    assert [item.active for item in items] == [True] * len(items)
    for values in ((False, True, False), (False, False, True), (True, False, True), (True, False, True),
                   (False, True, True)):
        for name, value in zip(names, values):
            setattr(tray.cnfg, name, value)     # by another program
        tray.on_settings_changed()
        tray.run_queue()
        assert [item.active for item in items] == list(values[:len(items)])
    assert tray.commands == [] and tray.saves == [], 'shown, not switched or saved again'
    items[0].set_active(True)                   # one click of the user switches it
    assert tray.cnfg.autoload_tray_icon is True
    assert tray.commands == [('tray entry', True)] and tray.saves == ['saved']


def test_barebones_tray_starts_with_the_stored_preferences(monkeypatch):
    """Those changed after the menu was made, and before the settings monitor started"""
    tray = _Tray(monkeypatch, systemd=False, barebones=True)
    items = [tray.scope[name] for name in ('autoload_tray_icon_item', 'start_splash_item', 'autostart_toshy_item')]
    tray.cnfg.autoload_tray_icon = tray.cnfg.autostart_config_nonsystemd = False
    tray.scope['main']()
    assert [item.active for item in items] == [False, True, False] and tray.saves == []


def test_the_setup_script_starts_the_session_monitor_after_enabling_all():
    """What the last report of an update relies on"""
    with open(file_named('scripts/bin/toshy-systemd-setup.sh'), encoding='utf-8') as script_file:
        script = script_file.read()
    names = script.partition('service_names=(')[2].partition(')')[0].replace('"', '').split()
    assert names[-1] == SESSMON and CONFIG in names, names
    loop = script.partition('for service_name in "${service_names[@]}"; do')[2].partition('\ndone')[0]
    assert 0 < loop.index('systemctl --user reenable') < loop.index('systemctl --user start'), loop


# End of file #
