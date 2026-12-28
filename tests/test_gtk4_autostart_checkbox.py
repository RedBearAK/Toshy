#!/usr/bin/env python3
"""
tests/test_gtk4_autostart_checkbox.py

The "Autostart Toshy" checkbox of the GTK 4 preferences app follows the units with systemd: the
panel's own methods, with a stand-in checkbox and a queue in place of GLib's main loop. Also which
buttons the same panel has with each config, and the texts of its keyboard type.
"""
__version__ = '20261228'

import os
import ast
import sys
import types
import pytest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

from toshy_common.preference_items import KBTYPE_GROUP      # noqa: E402

PANEL_PATH = os.path.join(SHIPPED_DIR, 'toshy_gui', 'gui', 'tools_panel.py')
APP_PATH = os.path.join(SHIPPED_DIR, 'toshy_gui', 'main_gtk4.py')
WANTED = ('show_autostart_toshy', 'read_autostart_services_state', 'get_autostart_toshy_state')


def _functions(path, names, scope):
    with open(path, encoding='utf-8') as source_file:
        tree = ast.parse(source_file.read(), path)
    picked = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name in names]
    assert len(picked) == len(names)
    exec(compile(ast.Module(body=picked, type_ignores=[]), path, 'exec'), scope)
    return {name: scope[name] for name in names}


class _Checkbox:
    def __init__(self, handler):
        self.active, self.blocked, self.handler = False, 0, handler

    def get_active(self):
        return self.active

    def set_active(self, state):
        if state != self.active:
            self.active = state
            if not self.blocked:
                self.handler(self)

    def handler_block_by_func(self, handler):
        self.blocked += 1

    def handler_unblock_by_func(self, handler):
        self.blocked -= 1


@pytest.fixture
def panel():
    queued, switched, units = [], [], {'enabled': False}

    def are_services_enabled(_runtime):
        if isinstance(units['enabled'], Exception):
            raise units['enabled']
        return units['enabled']
    scope = {'debug': lambda *args: None,
             'GLib': types.SimpleNamespace(idle_add=queued.append),
             'autostart_manager': types.SimpleNamespace(are_services_enabled=are_services_enabled)}
    panel_class = type('Panel', (), _functions(PANEL_PATH, WANTED, scope))
    panel = panel_class()
    panel.on_autostart_services_toggled = switched.append
    panel.autostart_services_checkbox = _Checkbox(switched.append)
    panel.autostart_switches = 0
    panel.runtime = types.SimpleNamespace(is_systemd=True)
    panel.queued, panel.switched, panel.units = queued, switched, units
    return panel


def _run_queue(panel):
    while panel.queued:
        assert panel.queued.pop(0)() is False


def test_follows_the_units_without_switching(panel):
    for enabled in (True, False, False, True):
        panel.units['enabled'] = enabled
        before = panel.autostart_services_checkbox.active
        panel.read_autostart_services_state()
        assert panel.autostart_services_checkbox.active == before, 'only shown in the main thread'
        _run_queue(panel)
        assert panel.autostart_services_checkbox.active == enabled
    assert panel.switched == [] and panel.autostart_services_checkbox.blocked == 0


def test_older_reading_does_not_undo_a_click(panel):
    panel.units['enabled'] = True
    panel.read_autostart_services_state()
    panel.autostart_switches += 1
    _run_queue(panel)
    assert panel.autostart_services_checkbox.active is False


def test_nothing_is_shown_when_it_cannot_be_read(panel):
    panel.units['enabled'] = OSError('no systemctl')
    panel.read_autostart_services_state()
    panel.runtime.is_systemd = False
    panel.units['enabled'] = True
    panel.read_autostart_services_state()
    assert panel.queued == []


def test_each_service_report_reads_the_state():
    callbacks, read = [], []
    monitor = types.SimpleNamespace(start_monitoring=lambda: None)
    scope = {'debug': lambda *args: None, 'runtime': types.SimpleNamespace(is_systemd=False),
             'SettingsMonitor': lambda _cnfg, callback: monitor,
             'ServiceMonitor': lambda callback: callbacks.append(callback) or monitor,
             'GLib': types.SimpleNamespace(idle_add=lambda *args: None)}
    setup_monitoring = _functions(APP_PATH, ('setup_monitoring',), scope)['setup_monitoring']
    tools_panel = types.SimpleNamespace(read_autostart_services_state=lambda: read.append('read'))
    window = types.SimpleNamespace(cnfg=None, tools_panel=tools_panel, update_service_status=None)
    setup_monitoring(types.SimpleNamespace(window=window))
    callbacks[0]('Active', 'Inactive')
    callbacks[0]('Active', 'Active')
    assert read == ['read', 'read']


def test_a_switch_is_counted_when_it_ends(panel):
    """Also one that fails, and only then: a reading made during the switch may be too old."""
    import subprocess
    counts = []

    def fail():
        counts.append(panel.autostart_switches)
        raise subprocess.CalledProcessError(1, 'systemctl')
    scope = {'debug': lambda *args: None, 'subprocess': subprocess,
             'shutil': types.SimpleNamespace(which=lambda name: name)}
    toggled = _functions(PANEL_PATH, ('on_autostart_services_toggled',), scope)['on_autostart_services_toggled']
    panel.service_manager = types.SimpleNamespace(enable_services=fail)
    panel.autostart_services_checkbox.active = True
    toggled(panel, panel.autostart_services_checkbox)
    assert counts == [0] and panel.autostart_switches == 1 and panel.switched == []
    assert panel.autostart_services_checkbox.active is False


def test_a_changed_setting_asks_systemd_nothing(panel):
    """The stored preference is shown without systemd; with it the service monitor's report is"""
    update = _functions(PANEL_PATH, ('_update_controls',), {'debug': lambda *args: None})['_update_controls']
    panel.units['enabled'] = AssertionError('systemctl was run')
    update(panel)
    assert panel.autostart_services_checkbox.active is False
    panel.runtime.is_systemd = False
    for stored in (True, False, False, True):
        panel.cnfg = types.SimpleNamespace(autostart_config_nonsystemd=stored)
        update(panel)
        assert panel.autostart_services_checkbox.active is stored
    assert panel.switched == []


def test_no_overlays_button_with_the_barebones_config(panel):
    class Column(list):
        def __init__(self, orientation, spacing):
            super().__init__()
    gtk = types.SimpleNamespace(Box=Column, Orientation=types.SimpleNamespace(VERTICAL='vertical'))
    create = _functions(PANEL_PATH, ('create_right_column',),
                        {'debug': lambda *args: None, 'Gtk': gtk})['create_right_column']
    for name in ('config_folder', 'services_log', 'overlays'):
        setattr(panel, f'create_{name}_button', lambda name=name: name)
    for barebones, buttons in ((False, ['config_folder', 'services_log', 'overlays']),
                               (True, ['config_folder', 'services_log'])):
        panel.runtime.barebones_config = barebones
        assert create(panel) == buttons


def test_keyboard_type_has_the_shared_texts(panel):
    gtk, shown = unittest.mock.MagicMock(), []
    create = _functions(PANEL_PATH, ('create_keyboard_type_control',),
                        {'Gtk': gtk, 'KBTYPE_GROUP': KBTYPE_GROUP, 'HELP_BUTTON_SIZE': 24}
                        )['create_keyboard_type_control']
    panel.parent_window, panel.cnfg = object(), types.SimpleNamespace(override_kbtype='IBM')
    panel.keyboard_types, panel.on_keyboard_type_changed = list(KBTYPE_GROUP.values), None
    panel.show_help_dialog = lambda *texts: shown.append(texts)
    create(panel)
    assert gtk.Label.call_args_list[0] == unittest.mock.call(label=KBTYPE_GROUP.group_label)
    signal, open_help = gtk.Button.return_value.connect.call_args[0]
    open_help(None)
    assert signal == 'clicked' and shown == [(KBTYPE_GROUP.help_title, KBTYPE_GROUP.help_text)]

# End of file #
