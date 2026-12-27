#!/usr/bin/env python3
"""
tests/test_settings_direct_update.py

SettingsMonitor is told of a change by the Settings object that has just loaded or saved it,
without polling. Real database files, a real observer, and real processes that make the changes.
Also: a control that is only made to show a setting does not save it.
"""
__version__ = '20261226'

import os
import ast
import sys
import time
import types
import sqlite3
import threading
import subprocess

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

if SHIPPED_DIR not in sys.path:
    sys.path.insert(0, SHIPPED_DIR)
from toshy_common import settings_class                 # noqa: E402
from toshy_common.monitoring import SettingsMonitor     # noqa: E402
from toshy_common.settings_class import Settings        # noqa: E402
from toshy_common.tray_icons import TRAY_ICON_SETS      # noqa: E402

GUI_DIR = os.path.join(SHIPPED_DIR, 'toshy_gui', 'gui')


class _Watched:
    """A Settings object with a monitor, which records what the callback sees"""

    def __init__(self, folder, name='forced_numpad'):
        self.cnfg, self.name = Settings(folder), name
        self.seen, self.threads = [], []
        self.arrived = threading.Condition()
        self.monitor = SettingsMonitor(self.cnfg, self.on_change)

    def on_change(self):
        with self.arrived:
            self.seen.append(getattr(self.cnfg, self.name))
            self.threads.append(threading.current_thread())
            self.arrived.notify_all()

    def wait_for(self, value, seconds=10):
        with self.arrived:
            return self.arrived.wait_for(lambda: self.seen and self.seen[-1] == value, seconds)


@pytest.fixture
def observers(monkeypatch):
    """Stops the observers that the test's Settings objects start"""
    started = []

    class RecordedObserver(settings_class.Observer):
        def start(self):
            started.append(self)
            super().start()
    monkeypatch.setattr(settings_class, 'Observer', RecordedObserver)
    yield started
    for observer in started:
        observer.stop()
        observer.join(5)


def test_no_thread_of_its_own(tmp_path):
    watched = _Watched(str(tmp_path))
    before = threading.active_count()
    watched.monitor.start_monitoring()
    assert threading.active_count() == before
    watched.monitor.stop_monitoring_thread()


def test_change_by_another_process_arrives_through_the_observer(tmp_path, observers):
    watched = _Watched(str(tmp_path))
    watched.cnfg.watch_database()
    watched.monitor.start_monitoring()
    change = ("import sys; sys.path.insert(0, sys.argv[1]); from toshy_common.settings_class import Settings; "
              "cnfg = Settings(sys.argv[2]); cnfg.forced_numpad = sys.argv[3] == 'True'; cnfg.save_settings()")
    for value in (False, True, False):
        subprocess.run([sys.executable, '-B', '-c', change, SHIPPED_DIR, str(tmp_path), str(value)], check=True,
                       timeout=30)
        assert watched.wait_for(value)
    assert threading.main_thread() not in watched.threads
    assert watched.seen == [False, True, False], 'once for each change'


def test_own_save_is_noticed_without_a_database_watcher(tmp_path):
    """As the overlays dialog and the main window, two monitors on one object"""
    watched = _Watched(str(tmp_path))
    others = []
    second = SettingsMonitor(watched.cnfg, lambda: others.append(watched.cnfg.forced_numpad))
    for monitor in (watched.monitor, second, second):       # started twice, called once
        monitor.start_monitoring()
    watched.cnfg.forced_numpad = False
    watched.cnfg.save_settings()
    watched.cnfg.load_settings()
    watched.cnfg.save_settings()
    assert watched.seen == others == [False]
    second.stop_monitoring_thread()
    second.stop_monitoring_thread()
    watched.cnfg.forced_numpad = True
    watched.cnfg.save_settings()
    assert (watched.seen, others) == ([False, True], [False])


def test_change_read_by_the_ui_itself_is_noticed(tmp_path):
    """The tray loads the settings before it shows them. The observer then finds nothing new."""
    watched, other = _Watched(str(tmp_path)), Settings(str(tmp_path))
    watched.monitor.start_monitoring()
    other.forced_numpad = False
    other.save_settings()
    watched.cnfg.load_settings()
    assert watched.seen == [False]


def test_change_between_making_and_starting_the_monitor(tmp_path):
    watched = _Watched(str(tmp_path))
    watched.cnfg.forced_numpad = False
    watched.cnfg.save_settings()
    assert watched.seen == []
    watched.monitor.start_monitoring()
    assert watched.seen == [False]


def test_failing_callback_ends_nothing(tmp_path, observers, monkeypatch):
    reported = []
    monkeypatch.setattr(settings_class, 'error', lambda message, *args, **kwargs: reported.append(message))
    watched, other = _Watched(str(tmp_path)), Settings(str(tmp_path))

    def fail():
        raise RuntimeError('the window is gone')
    SettingsMonitor(watched.cnfg, fail).start_monitoring()
    watched.monitor.start_monitoring()
    watched.cnfg.watch_database()
    for value in (False, True, False):
        other.forced_numpad = value
        other.save_settings()
        assert watched.wait_for(value)
    assert observers[0].is_alive()
    assert len(reported) == 3 and 'the window is gone' in reported[0]


def test_callback_may_load_and_save(tmp_path):
    """It runs in the thread that loaded or saved, so nothing may be locked then."""
    watched = _Watched(str(tmp_path))
    answers = iter(('ABC', 'US'))

    def answer():
        watched.cnfg.load_settings()
        watched.cnfg.optspec_layout = next(answers, 'US')
        watched.cnfg.save_settings()
    SettingsMonitor(watched.cnfg, answer).start_monitoring()
    watched.cnfg.forced_numpad = False
    saver = threading.Thread(target=watched.cnfg.save_settings, daemon=True)
    saver.start()
    saver.join(10)
    assert not saver.is_alive()
    after = Settings(str(tmp_path))
    assert (after.forced_numpad, after.optspec_layout) == (False, 'US')


def test_failed_save_is_not_reported_as_done(tmp_path):
    watched = _Watched(str(tmp_path))
    watched.monitor.start_monitoring()
    with sqlite3.connect(watched.cnfg.prefs_db_file_path) as cnxn:
        cnxn.execute("CREATE TRIGGER refuse BEFORE INSERT ON config_preferences BEGIN SELECT RAISE(ABORT, 'no'); END")
    watched.cnfg.forced_numpad = False
    with pytest.raises(sqlite3.Error):
        watched.cnfg.save_settings()
    assert watched.seen == []


def test_fast_series_ends_with_the_last_value(tmp_path, observers):
    """And with loads in the main thread meanwhile, as the tray does"""
    watched, other = _Watched(str(tmp_path), 'override_kbtype'), Settings(str(tmp_path))
    watched.cnfg.watch_database()
    watched.monitor.start_monitoring()
    kbtypes = ('IBM', 'Apple', 'Chromebook', 'Apple', 'IBM', 'Auto-Adapt', 'IBM')
    for count in range(60):
        other.override_kbtype = kbtypes[count % len(kbtypes)]
        other.save_settings()
        if count % 5 in (1, 3):
            watched.cnfg.load_settings()
        if count % 7 == 2:
            time.sleep(0.015)
    other.override_kbtype = 'Windows'         # not in the series
    other.save_settings()
    assert watched.wait_for('Windows')


# -------- Showing a setting saves nothing ------------------------------------

def _functions(path, names, scope):
    with open(path, encoding='utf-8') as source_file:
        tree = ast.parse(source_file.read(), path)
    found = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name in names]
    assert sorted(node.name for node in found) == sorted(names)
    exec(compile(ast.Module(body=found, type_ignores=[]), path, 'exec'), scope)
    return scope


class _Item:
    """A check item, or a dropdown with a number"""

    def __init__(self, state):
        self.state, self.handler = state, None

    def get_active(self):
        return self.state

    def set_active(self, state):
        if state != self.state:
            self.state = state
            self.handler(self)

    get_selected = get_active

    def set_selected(self, index):
        self.set_active(index)


class _LateItem(_Item):
    """A control for which a newer value arrives between its change and its handler's look at the
    settings, read by the observer's thread"""

    def __init__(self, state, newer_value_arrives, setting_value=None):
        super().__init__(state)
        self.newer_value_arrives, self.setting_value = newer_value_arrives, setting_value

    def set_active(self, state):
        if state != self.state:
            self.state = state
            self.newer_value_arrives()
            self.handler(self)


def test_tray_item_that_is_set_does_not_save():
    """Not even when a newer value was read since: 'toggled' then differs from the settings"""
    saved = []
    scope = _functions(os.path.join(SHIPPED_DIR, 'toshy_tray.py'),
                       ('for_user_changes', 'set_item_active_thread_safe'),
                       {'threading': threading, 'showing_a_setting': False})
    item = _Item(False)
    item.handler = scope['for_user_changes'](lambda widget, *args: saved.append(widget.get_active()))
    scope['set_item_active_thread_safe'](item, True)
    assert item.state is True and saved == []
    item.set_active(False)          # the user's click
    assert saved == [False]

    def fail(_state):
        raise RuntimeError
    with pytest.raises(RuntimeError):
        scope['set_item_active_thread_safe'](types.SimpleNamespace(set_active=fail))
    item.set_active(True)
    assert saved == [False, True], 'a failure leaves the handlers working'


def test_all_save_handlers_of_the_tray_are_for_user_changes():
    """Each function connected to 'toggled' that saves, but the one that blocks its own handler"""
    with open(os.path.join(SHIPPED_DIR, 'toshy_tray.py'), encoding='utf-8') as tray_file:
        tree = ast.parse(tray_file.read())
    connected = {node.args[1].id for node in ast.walk(tree)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                 and node.func.attr == 'connect' and node.args[0].value == 'toggled'}
    decorated = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
                 and any(isinstance(part, ast.Name) and part.id == 'for_user_changes' for part in node.decorator_list)}
    assert connected - decorated == {'fn_toggle_toshy_svcs_autostart', 'fn_save_autostart_config_setting'}


def test_preferences_app_shows_other_programs_changes_silently():
    changes = []
    cnfg = types.SimpleNamespace(autoload_tray_icon=False, start_splash=False, override_kbtype='IBM',
                                 save_settings=lambda: changes.append('saved'))
    scope = _functions(os.path.join(GUI_DIR, 'tools_panel.py'),
                       ('load_settings', '_update_controls', 'on_keyboard_type_changed', 'on_start_splash_toggled',
                        'on_autoload_tray_toggled'), {'debug': lambda *args: None})
    panel = types.SimpleNamespace(
        cnfg=cnfg, _loading=False, keyboard_types=['Auto-Adapt', 'Apple', 'Chromebook', 'IBM', 'Windows'],
        ntfy=types.SimpleNamespace(send_notification=changes.append), update_tray_autostart=changes.append,
        autoload_tray_checkbox=_Item(True), keyboard_type_dropdown=_Item(0),
        start_splash_checkbox=_LateItem(True, lambda: setattr(cnfg, 'start_splash', True)))
    panel._update_controls = lambda: scope['_update_controls'](panel)
    panel.autoload_tray_checkbox.handler = lambda item: scope['on_autoload_tray_toggled'](panel, item)
    panel.start_splash_checkbox.handler = lambda item: scope['on_start_splash_toggled'](panel, item)
    panel.keyboard_type_dropdown.handler = lambda item: scope['on_keyboard_type_changed'](panel, item, None)

    scope['load_settings'](panel)
    assert (panel.autoload_tray_checkbox.state, panel.start_splash_checkbox.state,
            panel.keyboard_type_dropdown.state) == (False, False, 3)
    assert changes == [] and cnfg.start_splash is True
    cnfg.start_splash = False
    panel.start_splash_checkbox.newer_value_arrives = lambda: None
    panel.start_splash_checkbox.set_active(True)
    assert changes == ['saved'] and cnfg.start_splash is True
    panel.keyboard_type_dropdown.set_selected(0)
    assert cnfg.override_kbtype == 'Auto-Adapt' and changes.count('saved') == 2



def test_settings_panel_does_not_store_an_older_value_over_a_newer_one():
    saved = []
    cnfg = types.SimpleNamespace(forced_numpad=True, multi_lang=False, capslock_mode='caps_is_cmd',
                                 optspec_layout='ABC')
    cnfg.save_settings = lambda: saved.append((cnfg.forced_numpad, cnfg.capslock_mode, cnfg.optspec_layout))
    scope = _functions(os.path.join(GUI_DIR, 'settings_panel_gtk4.py'),
                       ('load_settings', '_update_controls', 'on_switch_toggled', 'on_capslock_mode_toggled',
                        'on_optspec_toggled'), {'debug': lambda *args: None})

    def radio(value, attribute, newer_value):
        return _LateItem(False, lambda: setattr(cnfg, attribute, newer_value), value)
    panel = types.SimpleNamespace(
        cnfg=cnfg, _loading=False, runtime=types.SimpleNamespace(barebones_config=False),
        forced_numpad_switch=_LateItem(False, lambda: setattr(cnfg, 'forced_numpad', False)),
        capslock_mode_radios_dct={'caps_is_cmd': radio('caps_is_cmd', 'capslock_mode', 'caps_is_caps')},
        optspec_us_radio=radio('US', 'optspec_layout', 'Disabled'),
        optspec_abc_radio=radio('ABC', 'optspec_layout', 'Disabled'),
        optspec_disabled_radio=radio('Disabled', 'optspec_layout', 'US'))
    panel._update_controls = lambda: scope['_update_controls'](panel)
    controls = {panel.forced_numpad_switch: 'on_switch_toggled',
                panel.capslock_mode_radios_dct['caps_is_cmd']: 'on_capslock_mode_toggled',
                panel.optspec_abc_radio: 'on_optspec_toggled'}
    panel.forced_numpad_switch.setting_key = 'forced_numpad'
    for control, name in controls.items():
        control.handler = lambda item, name=name: scope[name](panel, item)

    scope['load_settings'](panel)
    assert all(control.state is True for control in controls)
    assert saved == [], 'only shown'
    assert (cnfg.forced_numpad, cnfg.capslock_mode, cnfg.optspec_layout) == (False, 'caps_is_caps', 'Disabled')

    for control in controls:                # the user's clicks
        control.state = False
        control.newer_value_arrives = lambda: None
        control.set_active(True)
    assert saved == [(True, 'caps_is_caps', 'Disabled'), (True, 'caps_is_cmd', 'Disabled'),
                     (True, 'caps_is_cmd', 'ABC')]


def test_tray_icon_set_dropdown_does_not_store_an_older_value_over_a_newer_one(tmp_path):
    cnfg, saved = Settings(str(tmp_path)), []
    cnfg.set_tray_icon_set('kde', 'symbolic')
    cnfg.save_settings = lambda: saved.append(cnfg.get_tray_icon_set('kde'))
    scope = _functions(os.path.join(GUI_DIR, 'bottom_panel_gtk4.py'),
                       ('on_tray_icon_set_changed', 'update_tray_icon_set'),
                       {'debug': lambda *args: None, 'TRAY_ICON_SETS': TRAY_ICON_SETS})
    dropdown = _LateItem(0, lambda: cnfg.set_tray_icon_set('kde', 'color'))
    panel = types.SimpleNamespace(cnfg=cnfg, desktop_env='kde', _loading=False, tray_icon_dropdown=dropdown)
    dropdown.handler = lambda item: scope['on_tray_icon_set_changed'](panel, item, None)
    scope['update_tray_icon_set'](panel)
    assert TRAY_ICON_SETS[dropdown.state] == 'symbolic'
    assert saved == [] and cnfg.get_tray_icon_set('kde') == 'color'
    dropdown.newer_value_arrives = lambda: None
    dropdown.set_selected(TRAY_ICON_SETS.index('grayscale'))
    assert saved == ['grayscale']


def test_theme_dropdown_does_not_store_an_older_value_over_a_newer_one():
    saved, cnfg = [], types.SimpleNamespace(gui_theme_mode='light')
    cnfg.save_settings = lambda: saved.append(cnfg.gui_theme_mode)
    scope = _functions(os.path.join(GUI_DIR, 'bottom_panel_gtk4.py'),
                       ('on_theme_changed', 'update_theme'), {'debug': lambda *args: None})
    dropdown = _LateItem(0, lambda: setattr(cnfg, 'gui_theme_mode', 'dark'))
    panel = types.SimpleNamespace(cnfg=cnfg, _loading=False, theme_dropdown=dropdown, apply_theme=lambda theme: None)
    dropdown.handler = lambda item: scope['on_theme_changed'](panel, item, None)
    scope['update_theme'](panel)
    assert dropdown.state == 1
    assert saved == [] and cnfg.gui_theme_mode == 'dark'
    dropdown.newer_value_arrives = lambda: None
    dropdown.set_selected(0)
    assert saved == ['auto']


# End of file #
