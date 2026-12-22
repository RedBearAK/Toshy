#!/usr/bin/env python3
"""
tests/test_start_notice_preference.py

The start notice's preference 'start_splash' (default on):

  - The Settings class stores, reads and prints it; a database from before it existed (no
    such row) reads as on; the start notice service ('scripts/toshy-start-notice.py') reads
    what the class wrote, and reads a damaged or missing database as on.
  - Each surface toggles the stored value: the terminal menu's Services section has the
    toggle item (its model, then the real 'toggle_pref' handler), the tray icon's Autostart
    Options submenu handler, and the preferences app's checkbox handler. Without systemd
    the tray does not offer it, and the menu and the app show it disabled. The tray and the
    app build GTK widgets when imported, so their handler functions are taken from the source
    and run against a stand-in widget and the real Settings class; that the widgets are
    built and shown is not exercised here.
"""
__version__ = '20261222'

import os
import ast
import sys
import types
import sqlite3
import tempfile

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(TESTS_DIR)
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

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
        assert 'start_splash            = False' in str(_settings(folder))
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
            assert item.enabled is is_systemd
        toggle = _function(os.path.join(REPO_DIR, 'toshy_common', 'terminal_menu',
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
    tray_path = os.path.join(REPO_DIR, 'toshy_tray.py')
    with tempfile.TemporaryDirectory() as folder:
        cnfg = _settings(folder)
        item = _Widget(True)
        namespace = {'cnfg': cnfg, 'start_splash_item': item,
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
    # Offered on systemd only (the config service shows the splash); the loader then has
    # no item to sync.
    assert 'start_splash_item = None\nif runtime.is_systemd:\n    start_splash_item = ' \
        in tray_text
    namespace = {'cnfg': None, 'start_splash_item': None}
    _function(tray_path, 'load_start_splash_setting', namespace=namespace)()


def test_preferences_app_handler_toggles():
    panel_path = os.path.join(REPO_DIR, 'toshy_gui', 'gui', 'tools_panel.py')
    with tempfile.TemporaryDirectory() as folder:
        cnfg = _settings(folder)
        handler = _function(panel_path, 'on_start_splash_toggled', 'ToolsPanel',
                            namespace={'debug': lambda *args, **kwargs: None})
        panel = types.SimpleNamespace(cnfg=cnfg)
        handler(panel, _Widget(False))
        assert _stored(cnfg.prefs_db_file_path) == 'False'
        handler(panel, _Widget(True))
        assert _stored(cnfg.prefs_db_file_path) == 'True'
    with open(panel_path, encoding='utf-8') as panel_file:
        panel_text = panel_file.read()
    assert 'Gtk.CheckButton(label="Start Splash")' in panel_text
    # Greyed out without systemd, as the services log button is.
    block = panel_text[panel_text.index('Gtk.CheckButton(label="Start Splash")'):]
    block = block[:block.index("connect('toggled', self.on_start_splash_toggled)")]
    assert 'if not self.runtime.is_systemd:' in block
    assert 'self.start_splash_checkbox.set_sensitive(False)' in block

# End of File #
