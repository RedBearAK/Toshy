#!/usr/bin/env python3
"""
tests/test_start_notice_preference.py

The start notice's preference 'start_splash' (default on):

  - The Settings class stores, reads and prints it; a database from before it existed (no
    such row) reads as on; the start notice service ('scripts/toshy-start-notice.py') reads
    what the class wrote, and reads a damaged or missing database as on.
  - Each surface toggles the stored value: the terminal menu's Services section has the
    toggle item (its model, then the real 'toggle_pref' handler), the tray icon's Autostart
    Options submenu handler, and the preferences app's checkbox handler. All three offer it
    with and without systemd (the config service and the config-only start both show the
    splash). The tray and the app build GTK widgets when imported, so their handler functions
    and the code that builds the switch are taken from the source and run against stand-in
    widgets and the real Settings class; that real GTK widgets are built and shown is not
    exercised here.
"""
__version__ = '20261226'

import os
import ast
import sys
import types
import sqlite3
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, TESTS_DIR     # noqa: E402
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

from toshy_common import control_texts                                # noqa: E402
from toshy_common.settings_class import Settings                      # noqa: E402
from toshy_common.terminal_menu import tmenu_model                     # noqa: E402
import start_notice_scenes as scenes                                 # noqa: E402


def _stored(db_path):
    with sqlite3.connect(db_path) as cnxn:
        row = cnxn.execute("SELECT value FROM config_preferences WHERE name = 'start_splash'"
                           ).fetchone()
    return None if row is None else row[0]


def _settings(folder):
    cnfg = Settings(folder)
    cnfg.ensure_database_setup()
    cnfg.load_settings()
    return cnfg


def test_settings_default_store_and_old_database():
    with tempfile.TemporaryDirectory() as folder:
        cnfg = _settings(folder)
        assert cnfg.start_splash is True
        assert _stored(cnfg.prefs_db_file_path) == 'True'
        cnfg.start_splash = False
        cnfg.save_settings()
        assert _stored(cnfg.prefs_db_file_path) == 'False'
        assert _settings(folder).start_splash is False
        assert 'start_splash = False' in ' '.join(str(_settings(folder)).split())
    # A database written before the setting existed: other rows, none for it.
    with tempfile.TemporaryDirectory() as folder:
        db_path = os.path.join(folder, 'toshy_user_preferences.sqlite')
        with sqlite3.connect(db_path) as cnxn:
            cnxn.execute('CREATE TABLE config_preferences (name TEXT PRIMARY KEY, value TEXT)')
            cnxn.execute("INSERT INTO config_preferences VALUES ('forced_numpad', 'False'), "
                         "('autoload_tray_icon', 'True'), ('gui_theme_mode', 'dark')")
        cnfg = _settings(folder)
        assert cnfg.start_splash is True and cnfg.forced_numpad is False
        assert _stored(db_path) is None


def test_service_reads_what_the_class_wrote():
    read_preference = scenes.notice.read_preference
    for value in (False, True, False):
        with tempfile.TemporaryDirectory() as home:
            assert read_preference(home) is True            # no database yet
            os.makedirs(os.path.join(home, '.config', 'toshy'))
            cnfg = _settings(os.path.join(home, '.config', 'toshy'))
            cnfg.start_splash = value
            cnfg.save_settings()
            assert read_preference(home) is value
    with tempfile.TemporaryDirectory() as home:
        folder = os.path.join(home, '.config', 'toshy')
        os.makedirs(folder)
        db_path = os.path.join(folder, 'toshy_user_preferences.sqlite')
        with open(db_path, 'wb') as db_file:
            db_file.write(b'not a database at all\n' * 40)
        assert read_preference(home) is True
        os.remove(db_path)
        with sqlite3.connect(db_path) as cnxn:
            cnxn.execute('CREATE TABLE other_table (name TEXT)')
        assert read_preference(home) is True
    assert read_preference(None) is True


def _function(source_path, name, class_name=None, namespace=None):
    """The function (or method) 'name' from a source file, compiled on its own and run in
    'namespace' for its globals."""
    with open(source_path, encoding='utf-8') as source_file:
        tree = ast.parse(source_file.read(), source_path)
    scope = tree.body
    if class_name:
        scope = next(node for node in tree.body
                     if isinstance(node, ast.ClassDef) and node.name == class_name).body
    found = [node for node in scope if isinstance(node, ast.FunctionDef) and node.name == name]
    assert len(found) == 1, (source_path, name)
    module = ast.Module(body=found, type_ignores=[])
    namespace = namespace if namespace is not None else {}
    exec(compile(module, source_path, 'exec'), namespace)
    return namespace[name]


class _Widget:
    def __init__(self, active):
        self.active = active

    def get_active(self):
        return self.active

    def set_active(self, active):
        self.active = active


class _GtkWidget:
    """A stand-in for any GTK widget: keeps its label and records each call made on it."""
    made = []

    def __init__(self, *args, **kwargs):
        self.label = kwargs.get('label')
        self.calls = []
        self.children = []
        _GtkWidget.made.append(self)

    def append(self, child):
        self.children.append(child)
        self.calls.append(('append', (child,)))

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        return lambda *args, **kwargs: self.calls.append((name, args))

    def called(self, name):
        return [args for call_name, args in self.calls if call_name == name]


def _stand_in_gtk():
    _GtkWidget.made = []
    return types.SimpleNamespace(
        Box=_GtkWidget, Label=_GtkWidget, Button=_GtkWidget, CheckButton=_GtkWidget,
        CheckMenuItem=_GtkWidget, Menu=_GtkWidget, MenuItem=_GtkWidget,
        Orientation=types.SimpleNamespace(VERTICAL='vertical', HORIZONTAL='horizontal'))


def test_terminal_menu_toggle():
    with tempfile.TemporaryDirectory() as folder:
        cnfg = _settings(folder)
        for is_systemd in (True, False):
            menu_ctx = tmenu_model.MenuContext(is_systemd=is_systemd, barebones_config=True,
                                               has_gui_display=False)
            menu_ctx.expanded.add(tmenu_model.SECTION_SERVICES)
            items = [item for item in tmenu_model.build_visible_items(cnfg, menu_ctx)
                     if item.item_id == 'pref_start_splash']
            assert len(items) == 1, 'shown with the barebones config too'
            item = items[0]
            assert item.text == 'Start Splash' and item.checked is True
            assert item.action == 'toggle_pref' and item.payload == 'start_splash'
            assert item.enabled is True and item.disabled_reason == ''
            busy_ctx = tmenu_model.MenuContext(is_systemd=is_systemd, barebones_config=True,
                                               has_gui_display=False, busy=True)
            busy_ctx.expanded.add(tmenu_model.SECTION_SERVICES)
            busy_item = next(entry for entry in tmenu_model.build_visible_items(cnfg, busy_ctx)
                             if entry.item_id == 'pref_start_splash')
            assert busy_item.enabled is False and busy_item.disabled_reason
        toggle = _function(os.path.join(SHIPPED_DIR, 'toshy_common', 'terminal_menu',
                                        'tmenu_main.py'), '_do_toggle_pref', 'TerminalMenuApp')
        app = types.SimpleNamespace(cnfg=cnfg)
        toggle(app, item)
        assert _stored(cnfg.prefs_db_file_path) == 'False' and cnfg.start_splash is False
        menu_ctx = tmenu_model.MenuContext(is_systemd=True, barebones_config=False,
                                           has_gui_display=True)
        menu_ctx.expanded.add(tmenu_model.SECTION_SERVICES)
        item = next(item for item in tmenu_model.build_visible_items(cnfg, menu_ctx)
                    if item.item_id == 'pref_start_splash')
        assert item.checked is False
        toggle(app, item)
        assert _stored(cnfg.prefs_db_file_path) == 'True'


def test_tray_handler_toggles():
    tray_path = os.path.join(SHIPPED_DIR, 'toshy_tray.py')
    with tempfile.TemporaryDirectory() as folder:
        cnfg = _settings(folder)
        item = _Widget(True)
        namespace = {'cnfg': cnfg, 'start_splash_item': item, 'for_user_changes': lambda handler: handler,
                     'set_item_active_thread_safe': lambda widget, value: widget.set_active(value)}
        _function(tray_path, 'load_start_splash_setting', namespace=namespace)
        save = _function(tray_path, 'fn_save_start_splash_setting', namespace=namespace)
        item.active = False
        save(item)
        assert _stored(cnfg.prefs_db_file_path) == 'False' and item.active is False
        item.active = True
        save(item)
        assert _stored(cnfg.prefs_db_file_path) == 'True'
    with open(tray_path, encoding='utf-8') as tray_file:
        tray_text = tray_file.read()
    assert 'Gtk.CheckMenuItem(label="Start Splash")' in tray_text
    assert 'autostart_submenu.append(start_splash_item)' in tray_text
    assert 'GLib.idle_add(load_start_splash_setting)' in tray_text


def test_tray_offers_the_switch_without_systemd():
    """The tray's module-level statements that make the item (any top-level statement that
    names 'start_splash_item', a condition around them included), run without systemd."""
    tray_path = os.path.join(SHIPPED_DIR, 'toshy_tray.py')
    with open(tray_path, encoding='utf-8') as tray_file:
        tree = ast.parse(tray_file.read(), tray_path)
    found = [node for node in tree.body
             if not isinstance(node, (ast.FunctionDef, ast.ClassDef))
             and any(isinstance(name, ast.Name) and name.id == 'start_splash_item'
                     for name in ast.walk(node))]
    assert found, 'the tray makes a start splash item'
    with tempfile.TemporaryDirectory() as folder:
        cnfg = _settings(folder)
        cnfg.start_splash = False
        for is_systemd in (False, True):
            gtk = _stand_in_gtk()
            submenu = _GtkWidget()
            namespace = {'Gtk': gtk, 'cnfg': cnfg, 'autostart_submenu': submenu,
                         'runtime': types.SimpleNamespace(is_systemd=is_systemd),
                         'fn_save_start_splash_setting': 'the save handler'}
            exec(compile(ast.Module(body=found, type_ignores=[]), tray_path, 'exec'), namespace)
            items = [child for child in submenu.children if child.label == 'Start Splash']
            assert len(items) == 1, is_systemd
            assert items[0].called('set_active') == [(False,)]
            assert items[0].called('connect') == [('toggled', 'the save handler')]
            assert not items[0].called('set_sensitive')


def test_preferences_app_handler_toggles():
    panel_path = os.path.join(SHIPPED_DIR, 'toshy_gui', 'gui', 'tools_panel.py')
    with tempfile.TemporaryDirectory() as folder:
        cnfg = _settings(folder)
        handler = _function(panel_path, 'on_start_splash_toggled', 'ToolsPanel',
                            namespace={'debug': lambda *args, **kwargs: None})
        panel = types.SimpleNamespace(cnfg=cnfg, _loading=False)
        handler(panel, _Widget(False))
        assert _stored(cnfg.prefs_db_file_path) == 'False'
        handler(panel, _Widget(True))
        assert _stored(cnfg.prefs_db_file_path) == 'True'
    with open(panel_path, encoding='utf-8') as panel_file:
        panel_text = panel_file.read()
    assert 'Gtk.CheckButton(label=control_texts.START_SPLASH.label)' in panel_text
    assert control_texts.START_SPLASH.label == 'Start Splash'


def test_preferences_app_offers_the_switch_without_systemd():
    """The app's 'create_autostart_controls', run with stand-in GTK widgets without systemd:
    the checkbox is sensitive and connected, and its tooltip and the help say nothing of
    systemd."""
    panel_path = os.path.join(SHIPPED_DIR, 'toshy_gui', 'gui', 'tools_panel.py')
    shown_help = []
    with tempfile.TemporaryDirectory() as folder:
        cnfg = _settings(folder)
        cnfg.start_splash = False
        for is_systemd in (False, True):
            gtk = _stand_in_gtk()
            create = _function(panel_path, 'create_autostart_controls', 'ToolsPanel',
                               namespace={'Gtk': gtk, 'HELP_BUTTON_SIZE': 20,
                                          'control_texts': control_texts})
            panel = types.SimpleNamespace(
                cnfg=cnfg, parent_window='a window',
                runtime=types.SimpleNamespace(is_systemd=is_systemd),
                get_autostart_toshy_state=lambda: True,
                on_autostart_services_toggled='autostart handler',
                on_autoload_tray_toggled='tray handler',
                on_start_splash_toggled='splash handler',
                show_help_dialog=lambda title, text: shown_help.append(text))
            create(panel)
            boxes = [widget for widget in _GtkWidget.made if widget.label == 'Start Splash']
            assert len(boxes) == 1 and boxes[0] is panel.start_splash_checkbox
            box = boxes[0]
            assert box.called('set_active') == [(False,)]
            assert box.called('connect') == [('toggled', 'splash handler')]
            assert not box.called('set_sensitive'), is_systemd
            assert [args[0] for args in box.called('set_tooltip_text')] == [
                'Show a splash window when Toshy starts']
            help_buttons = [widget for widget in _GtkWidget.made if widget.label == '?']
            assert len(help_buttons) == 1
            for _signal, handler in help_buttons[0].called('connect'):
                handler(help_buttons[0])
    assert len(shown_help) == 2
    splash_help = shown_help[0][shown_help[0].index('Start Splash'):]
    assert 'systemd systems only' not in splash_help and 'config-only' in splash_help

# End of File #
