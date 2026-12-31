#!/usr/bin/env python3
"""
tests/test_tray_icon_sets.py

The tray icon's icon sets and their preference, which is stored for each desktop:

  - 'toshy_common/tray_icons.py': the set for each preference and desktop, and the icon for each
    state, with the active icon where the tray icon cannot follow the services.
  - The Settings class stores, reads and prints one choice for each desktop, and keeps those of the
    other desktops when it saves; an unknown stored value is reported and read as the default; a
    desktop without a choice reads as the default. The settings monitor reports a changed choice.
  - The tray: its functions and the statements that make the indicator and the submenu are taken
    from the source and run, with its main(), against stand-in widgets, a stand-in main loop
    queue and the real Settings class. A change of the set, made in the menu or by another program, shows the icon
    of the current state in the new set.
  - Where animations are on, a new choice is shown in steps through all sets, also between
    'auto' and the set that it means.
  - The preferences app's dropdown handlers, taken from the source in the same way.
  - The icon files: each name has a file, the setup script installs all of them and the removal
    script removes them, and each parses and has no filters. The color
    and grayscale ones are opaque.
"""
__version__ = '20261230'

import os
import re
import ast
import sys
import types
import shutil
import sqlite3
import tempfile
import itertools
import threading
import subprocess
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir     # noqa: E402

from toshy_common import settings_class, tray_icons               # noqa: E402
from toshy_common.monitoring import SettingsMonitor             # noqa: E402
from toshy_common.settings_class import Settings                  # noqa: E402

ASSETS_DIR = os.path.join(SHIPPED_DIR, 'assets')
TRAY_PATH = os.path.join(SHIPPED_DIR, 'toshy_tray.py')
APP_PATH = os.path.join(SHIPPED_DIR, 'toshy_gui', 'main_gtk4.py')
PANEL_PATH = os.path.join(SHIPPED_DIR, 'toshy_gui', 'gui', 'bottom_panel_gtk4.py')
APP_ICON = 'toshy_app_icon_rainbow'
OLD_NAMES = ('toshy_app_icon_rainbow_inverse', 'toshy_app_icon_rainbow_inverse_grayscale')
COLOR = tray_icons.TRAY_ICON_NAMES['color']
GRAYSCALE = tray_icons.TRAY_ICON_NAMES['grayscale']
SYMBOLIC = tray_icons.TRAY_ICON_NAMES['symbolic']
ALL_NAMES = [name for names in (COLOR, GRAYSCALE, SYMBOLIC) for name in names.values()]
SVG = '{http://www.w3.org/2000/svg}'
HEX_COLOR_RGX = re.compile(r'^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$')


# -------- The rules ----------------------------------------------------------

def test_set_for_each_preference_and_desktop():
    for preference in ('auto', 'color', 'symbolic', 'sparkly', None):
        assert tray_icons.resolve_icon_set(preference, 'lxde') == 'color', preference
    assert tray_icons.resolve_icon_set('grayscale', 'lxde') == 'grayscale'
    for desktop in ('kde', 'gnome', 'cosmic', 'none_detected', None):
        assert tray_icons.resolve_icon_set('color', desktop) == 'color'
        assert tray_icons.resolve_icon_set('grayscale', desktop) == 'grayscale'
        assert tray_icons.resolve_icon_set('symbolic', desktop) == 'symbolic'
        for preference in ('auto', 'sparkly', '', None):
            wanted = 'symbolic' if desktop == 'cosmic' else 'color'
            assert tray_icons.resolve_icon_set(preference, desktop) == wanted, (preference, desktop)


def test_values_labels_and_names_agree():
    assert tray_icons.TRAY_ICON_SET_DEFAULT == 'auto'
    assert set(tray_icons.TRAY_ICON_SETS) == {'auto'} | set(tray_icons.TRAY_ICON_NAMES)
    assert set(tray_icons.TRAY_ICON_SET_LABELS) == set(tray_icons.TRAY_ICON_SETS)
    assert set(COLOR) == set(GRAYSCALE) == set(SYMBOLIC) == {'active', 'inactive', 'undefined'}
    assert len(set(ALL_NAMES)) == 9
    for collection in (tray_icons.SYMBOLIC_ICON_DESKTOPS, tray_icons.NO_SYMBOLIC_ICON_DESKTOPS,
                       tray_icons.NO_ICON_STEPS_DESKTOPS):
        assert isinstance(collection, tuple), 'a lone string would match parts of names'
    assert not set(tray_icons.SYMBOLIC_ICON_DESKTOPS) & set(tray_icons.NO_SYMBOLIC_ICON_DESKTOPS)
    for name in SYMBOLIC.values():
        assert name.endswith('-symbolic') and name[:-len('-symbolic')] not in ALL_NAMES, name
    for name in list(COLOR.values()) + list(GRAYSCALE.values()):
        assert not name.endswith('-symbolic'), 'panels would recolor it'


def test_icon_for_each_state():
    for state in ('active', 'inactive', 'undefined'):
        assert tray_icons.tray_icon_name('auto', 'kde', True, state) == COLOR[state]
        assert tray_icons.tray_icon_name('symbolic', 'kde', True, state) == SYMBOLIC[state]
        # Nothing reports the state
        assert tray_icons.tray_icon_name('auto', 'kde', False, state) == COLOR['active']
        assert tray_icons.tray_icon_name('symbolic', 'xfce', False, state) == SYMBOLIC['active']
    assert tray_icons.tray_icon_name('color', 'kde', True, 'on fire') == COLOR['undefined']


# -------- The preference -----------------------------------------------------

def _stored(cnfg, new_value=None, desktop='kde'):
    row_name = f'tray_icon_set_{desktop}'
    with sqlite3.connect(cnfg.prefs_db_file_path) as cnxn:
        if new_value is not None:
            cnxn.execute('INSERT OR REPLACE INTO config_preferences VALUES (?, ?)', (row_name, new_value))
        row = cnxn.execute('SELECT value FROM config_preferences WHERE name = ?', (row_name,)).fetchone()
    return None if row is None else row[0]


def _choose(folder, desktop, value):
    """What a program used on that desktop does"""
    cnfg = Settings(folder)
    cnfg.set_tray_icon_set(desktop, value)
    cnfg.save_settings()


def test_preference_round_trip():
    with tempfile.TemporaryDirectory() as folder:
        assert Settings(folder).get_tray_icon_set('kde') == 'auto'
        for desktop in ('cosmic', 'lxde', 'kde'):
            for value in ('symbolic', 'color', 'grayscale', 'auto', 'color', 'grayscale'):
                _choose(folder, desktop, value)
                other = Settings(folder)
                assert _stored(other, desktop=desktop) == value == other.get_tray_icon_set(desktop)
                assert f"'{desktop}': '{value}'" in str(other)
                assert dict(other.get_settings_list())['tray_icon_sets'][desktop] == value


def test_each_desktop_keeps_its_own_choice():
    choices = {'cosmic': 'color', 'kde': 'symbolic', 'lxde': 'grayscale'}
    with tempfile.TemporaryDirectory() as folder:
        for desktop, value in choices.items():
            _choose(folder, desktop, value)
        # Saves by a program that does not know the desktop, and by one on yet another desktop
        cnfg = Settings(folder)
        cnfg.forced_numpad = False
        cnfg.save_settings()
        _choose(folder, 'gnome', 'symbolic')
        _choose(folder, 'cosmic', 'grayscale')
        after = Settings(folder)
        for desktop, value in {**choices, 'gnome': 'symbolic', 'cosmic': 'grayscale', 'xfce': 'auto'}.items():
            assert after.get_tray_icon_set(desktop) == value, desktop
        assert after.forced_numpad is False


def test_choice_made_since_is_kept_after_a_reload():
    with tempfile.TemporaryDirectory() as folder:
        _choose(folder, 'cosmic', 'color')
        early = Settings(folder)
        _choose(folder, 'cosmic', 'grayscale')
        _choose(folder, 'gnome', 'symbolic')
        early.load_settings()                   # what the database watcher does
        early.set_tray_icon_set('kde', 'color')
        early.save_settings()
        after = Settings(folder)
        assert [after.get_tray_icon_set(desktop) for desktop in ('cosmic', 'gnome', 'kde')] == [
            'grayscale', 'symbolic', 'color']


def test_changed_choice_is_noticed():
    """By the settings monitor of the tray and the preferences app, after a reload"""
    with tempfile.TemporaryDirectory() as folder:
        cnfg = Settings(folder)
        monitor = SettingsMonitor(cnfg, None)
        for desktop, value in (('kde', 'color'), ('cosmic', 'grayscale'), ('kde', 'symbolic')):
            before = monitor._get_settings_list()
            cnfg.load_settings()
            assert monitor._get_settings_list() == before, 'nothing changed'
            _choose(folder, desktop, value)
            cnfg.load_settings()
            assert monitor._get_settings_list() != before, (desktop, value)
        before = monitor._get_settings_list()
        cnfg.set_tray_icon_set('kde', 'grayscale')
        assert monitor._get_settings_list() != before, 'a choice made in the same program'


def test_unknown_desktop_has_one_choice():
    with tempfile.TemporaryDirectory() as folder:
        _choose(folder, None, 'grayscale')
        cnfg = Settings(folder)
        assert _stored(cnfg, desktop='none_detected') == 'grayscale'
        for desktop in (None, '', 'none_detected'):
            assert cnfg.get_tray_icon_set(desktop) == 'grayscale'
        assert cnfg.get_tray_icon_set('kde') == 'auto'


def test_unknown_or_missing_value():
    reported = []
    saved_error = settings_class.error
    settings_class.error = lambda message, *args, **kwargs: reported.append(message)
    try:
        with tempfile.TemporaryDirectory() as folder:
            _choose(folder, 'cosmic', 'grayscale')
            cnfg = Settings(folder)
            for value in ('sparkly', 'Color', ''):
                cnfg.set_tray_icon_set('kde', 'symbolic')
                _stored(cnfg, value)
                reported.clear()
                cnfg.load_settings()
                assert cnfg.get_tray_icon_set('kde') == 'auto', value
                assert cnfg.get_tray_icon_set('cosmic') == 'grayscale', 'the others are read as they are'
                assert len(reported) == 1 and f"tray_icon_set_kde '{value}'" in reported[0], reported
            reported.clear()
            cnfg.set_tray_icon_set('cosmic', 'sparkly')
            assert cnfg.get_tray_icon_set('cosmic') == 'grayscale' and len(reported) == 1
            with sqlite3.connect(cnfg.prefs_db_file_path) as cnxn:
                cnxn.execute("DELETE FROM config_preferences WHERE name LIKE 'tray_icon_set%'")
            reported.clear()
            cnfg.load_settings()
            assert cnfg.get_tray_icon_set('cosmic') == 'auto' and not reported, 'a removed row is forgotten'
    finally:
        settings_class.error = saved_error


# -------- The tray -----------------------------------------------------------

class _MenuItem:
    """A menu item, menu or radio item. Radio items of a group are exclusive and call their
    'toggled' handlers as GTK does: the item switched off, then the one switched on."""

    def __init__(self, label=None):
        self.label, self.children, self.handlers, self.group = label, [], [], [self]
        self.active, self.sensitive = False, True

    @classmethod
    def new_with_label(cls, group, label):
        item = cls(label)
        if group is None:
            item.active = True
        else:
            group.append(item)
            item.group = group
        return item

    def get_group(self):
        return self.group

    def connect(self, signal, handler, *args):
        assert signal == 'toggled'
        self.handlers.append((handler, args))

    def get_active(self):
        return self.active

    def set_active(self, state):
        if state == self.active or not state:
            return
        before = next(item for item in self.group if item.active)
        before.active, self.active = False, True
        for item in (before, self):
            for handler, args in item.handlers:
                handler(item, *args)

    def append(self, child):
        self.children.append(child)

    def set_sensitive(self, state):
        self.sensitive = state

    set_submenu = append


class _Indicator:
    def __init__(self, _id, icon_name, category):
        self.shown = [(icon_name, None)]

    def set_icon_full(self, icon_name, description):
        self.shown.append((icon_name, description))

    @property
    def icon(self):
        return self.shown[-1][0]

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        return lambda *args: None


def _names_in(node):
    return {part.id for part in ast.walk(node) if isinstance(part, ast.Name)}


class _Tray:
    """The parts of 'toshy_tray.py' that make and update the tray icon, and its main(), run on
    stand-ins. 'stored_before_main' is an icon set that another program stores before main()."""

    def __init__(self, folder, desktop='kde', systemd=True, systemctl='/usr/bin/systemctl', barebones=False,
                 stored_before_main=None, animations=False):
        with open(TRAY_PATH, encoding='utf-8') as tray_file:
            tree = ast.parse(tray_file.read(), TRAY_PATH)
        functions = {'main', 'update_tray_icon', 'tray_icon_description', 'show_state_icon', 'show_next_icon_step',
                     'start_icon_steps', 'load_tray_icon_set_submenu_settings', 'save_tray_icon_set_setting',
                     'for_user_changes', 'set_item_active_thread_safe'}
        made = {'tray_gets_status', 'tray_icon_state', 'tray_icon_set_shown', 'tray_icon_set_wanted',
                'TRAY_ICON_STEP_MS', 'tray_icon_steps', 'tray_icon_steps_timer', 'tray_indicator',
                'tray_icon_set_submenu', 'tray_icon_set_submenu_item', 'tray_icon_set_items_dct', 'group_tray_icon_set'}
        picked = [node for node in tree.body
                  if (isinstance(node, ast.FunctionDef) and node.name in functions)
                  or (isinstance(node, (ast.Assign, ast.Expr, ast.For, ast.If)) and _names_in(node) & made)]
        main_def = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'main')
        self.queue, self.menu, self.monitoring, self.timeouts = [], _MenuItem(), [], []
        self.cnfg, self.desktop = Settings(folder), desktop
        self.scope = {
            'os': os, 'cnfg': self.cnfg, 'main_menu': self.menu,
            'env_ctx': types.SimpleNamespace(DESKTOP_ENV=desktop),
            'runtime': types.SimpleNamespace(is_systemd=systemd, barebones_config=barebones),
            'shutil': types.SimpleNamespace(which=lambda name: systemctl),
            'GLib': types.SimpleNamespace(
                idle_add=lambda *call: self.queue.append(call),
                timeout_add=self.add_timeout, source_remove=self.remove_timeout,
                MainLoop=lambda: types.SimpleNamespace(run=lambda: None)),
            'TOSHY_PART': 'tray', 'TOSHY_PART_NAME': 'Tray',
            'ProcessManager': lambda *args: types.SimpleNamespace(initialize=lambda: None),
            'SettingsMonitor': lambda _cnfg, callback: self.monitor('settings', callback),
            'ServiceMonitor': lambda callback: self.monitor('services', callback),
            'subprocess': types.SimpleNamespace(run=lambda *args, **kwargs: None),
            'error': lambda *args: None,
            'Gtk': types.SimpleNamespace(
                Menu=_MenuItem, MenuItem=_MenuItem, RadioMenuItem=_MenuItem,
                Settings=types.SimpleNamespace(get_default=lambda: types.SimpleNamespace(
                    get_property=lambda name: {'gtk-enable-animations': animations}[name]))),
            'AppIndicator3': types.SimpleNamespace(
                Indicator=types.SimpleNamespace(new=_Indicator),
                IndicatorCategory=types.SimpleNamespace(APPLICATION_STATUS=0),
                IndicatorStatus=types.SimpleNamespace(ACTIVE=1)),
            'threading': threading, 'showing_a_setting': False,
            'toshy_config_status_item': types.SimpleNamespace(set_label=lambda text: None),
            'session_monitor_status_item': types.SimpleNamespace(set_label=lambda text: None),
            'load_autostart_services_state': lambda: None,
        }
        for name in ('TRAY_ICON_SETS', 'TRAY_ICON_SET_LABELS', 'NO_SYMBOLIC_ICON_DESKTOPS', 'NO_ICON_STEPS_DESKTOPS',
                     'TRAY_ICON_NAMES',
                     'resolve_icon_set', 'tray_icon_name'):
            self.scope[name] = getattr(tray_icons, name)
        in_every_menu = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
        for name in re.findall(r'\b(load_\w+)', ast.unparse(main_def)):
            if name in in_every_menu or not barebones:
                self.scope.setdefault(name, lambda: None)
        exec(compile(ast.Module(body=picked, type_ignores=[]), TRAY_PATH, 'exec'), self.scope)
        self.indicator = self.scope['tray_indicator']
        self.items = self.scope['tray_icon_set_items_dct']
        if stored_before_main:
            _stored(self.cnfg, stored_before_main, desktop)
        self.scope['main']()

    def monitor(self, name, callback):
        setattr(self, f'on_{name}_changed', callback)
        return types.SimpleNamespace(start_monitoring=lambda: self.monitoring.append(name))

    def submenu_item(self):
        return next(child for child in self.menu.children if child.label == 'Tray Icon Set')

    def run_queue(self):
        """The main loop: everything queued so far, with nothing left to repeat"""
        while self.queue:
            function, *args = self.queue.pop(0)
            assert not function(*args), function

    def add_timeout(self, _ms, function):
        self.last_timeout_id = getattr(self, 'last_timeout_id', 0) + 1
        self.timeouts.append((self.last_timeout_id, function))
        return self.last_timeout_id

    def remove_timeout(self, timeout_id):
        assert timeout_id in [known_id for known_id, _function in self.timeouts]
        self.timeouts = [entry for entry in self.timeouts if entry[0] != timeout_id]

    def tick(self):
        """One timeout goes off"""
        assert len(self.timeouts) == 1, 'one chain at most'
        entry = self.timeouts[0]
        if not entry[1]() and entry in self.timeouts:
            self.timeouts.remove(entry)

    def run_timeouts(self):
        """Until no timeout is left"""
        for _count in range(20):
            if not self.timeouts:
                return
            self.tick()
        raise AssertionError('the timeouts do not end')

    def services(self, config, sessmon):
        self.on_services_changed(config, sessmon)
        self.run_queue()

    def another_program_sets(self, value, desktop=None):
        _choose(self.cnfg.config_dir_path, desktop or self.desktop, value)
        self.cnfg.load_settings()               # what the database watcher does
        self.on_settings_changed()     # what the settings monitor does
        self.run_queue()

    def active_values(self):
        return [value for value, item in self.items.items() if item.active]


def test_tray_follows_the_services():
    with tempfile.TemporaryDirectory() as folder:
        tray = _Tray(folder)
        assert tray.indicator.icon == COLOR['undefined'], 'until the first report'
        for config, sessmon, state in (('Active', 'Active', 'active'), ('Inactive', 'Active', 'undefined'),
                                       ('Inactive', 'Inactive', 'inactive'), ('Unknown', 'Unknown', 'undefined'),
                                       ('Active', 'Active', 'active')):
            tray.services(config, sessmon)
            assert tray.indicator.shown[-1] == (COLOR[state], f'Toshy Tray Icon {state.capitalize()}')


def test_set_changed_by_another_program_keeps_the_state():
    for barebones in (False, True):
        with tempfile.TemporaryDirectory() as folder:
            tray = _Tray(folder, barebones=barebones)
            tray.cnfg.save_settings = lambda: pytest.fail("the tray saved another program's change again")
            tray.another_program_sets('symbolic')
            assert tray.indicator.icon == SYMBOLIC['undefined']
            tray.services('Inactive', 'Inactive')
            assert tray.indicator.icon == SYMBOLIC['inactive']
            for value, names in (('color', COLOR), ('grayscale', GRAYSCALE), ('symbolic', SYMBOLIC),
                                 ('auto', COLOR)):
                tray.another_program_sets(value)
                assert tray.indicator.icon == names['inactive'], value
                assert tray.active_values() == [value]
            tray.services('Active', 'Active')
            tray.another_program_sets('symbolic')
            assert tray.indicator.icon == SYMBOLIC['active']


def test_set_chosen_in_the_menu():
    with tempfile.TemporaryDirectory() as folder:
        tray = _Tray(folder, barebones=True)
        radio_items = tray.submenu_item().children[0].children
        assert [item.label for item in radio_items] == ['Auto*', 'Color', 'Grayscale', 'Symbolic']
        assert tray.active_values() == ['auto']
        saves = []
        real_save = tray.cnfg.save_settings
        tray.cnfg.save_settings = lambda: (saves.append(tray.cnfg.get_tray_icon_set('kde')), real_save())
        tray.services('Active', 'Active')
        for value, names in (('symbolic', SYMBOLIC), ('grayscale', GRAYSCALE), ('color', COLOR), ('auto', COLOR)):
            saves.clear()
            tray.items[value].set_active(True)
            assert tray.indicator.icon == names['active'] and _stored(tray.cnfg) == value
            tray.on_settings_changed()     # the monitor reports the tray's own change
            tray.run_queue()
            assert saves == [value], 'saved once, not again by the echo'
            assert tray.active_values() == [value]


def _steps(old, new):
    """The old set, the one that is neither, the new one"""
    other, = [icon_set for icon_set in (COLOR, GRAYSCALE, SYMBOLIC) if icon_set not in (old, new)]
    return [old['active'], old['inactive'], old['undefined'],
            other['undefined'], other['inactive'], other['active'],
            new['active'], new['inactive'], new['undefined']]


def test_new_set_is_shown_in_steps():
    with tempfile.TemporaryDirectory() as folder:
        tray = _Tray(folder, animations=True)
        tray.services('Inactive', 'Inactive')
        assert not tray.timeouts, 'not for a state'
        for value, steps, final in (('symbolic', _steps(COLOR, SYMBOLIC), SYMBOLIC),
                                    ('auto', _steps(SYMBOLIC, COLOR), COLOR)):
            tray.indicator.shown.clear()
            tray.items[value].set_active(True)
            tray.on_settings_changed()     # the monitor's echo starts nothing new
            tray.run_queue()
            tray.run_timeouts()
            assert [icon for icon, _text in tray.indicator.shown] == steps + [final['inactive']]
            assert {text for _icon, text in tray.indicator.shown} == {'Toshy Tray Icon Inactive'}


def test_steps_between_auto_and_the_set_it_means():
    """The icon ends up the same, but the choice is new"""
    through_all = {
        ('kde', 'color'): [
            COLOR['active'], COLOR['inactive'], COLOR['undefined'],
            GRAYSCALE['undefined'], GRAYSCALE['inactive'], GRAYSCALE['active'],
            SYMBOLIC['active'], SYMBOLIC['inactive'], SYMBOLIC['undefined'],
            COLOR['undefined'], COLOR['inactive'], COLOR['active']],
        ('cosmic', 'symbolic'): [
            SYMBOLIC['active'], SYMBOLIC['inactive'], SYMBOLIC['undefined'],
            COLOR['undefined'], COLOR['inactive'], COLOR['active'],
            GRAYSCALE['active'], GRAYSCALE['inactive'], GRAYSCALE['undefined'],
            SYMBOLIC['undefined'], SYMBOLIC['inactive'], SYMBOLIC['active']],
    }
    for (desktop, same_set), steps in through_all.items():
        with tempfile.TemporaryDirectory() as folder:
            tray = _Tray(folder, desktop=desktop, animations=True)
            tray.services('Inactive', 'Inactive')
            for choose in (lambda value: tray.items[value].set_active(True), tray.another_program_sets):
                for value in (same_set, 'auto'):
                    tray.indicator.shown.clear()
                    choose(value)
                    tray.on_settings_changed()      # the monitor's echo starts nothing new
                    tray.run_queue()
                    tray.run_timeouts()
                    assert [icon for icon, _text in tray.indicator.shown] == (
                        steps + [tray_icons.TRAY_ICON_NAMES[same_set]['inactive']]), (desktop, value)
                    assert tray.active_values() == [value] and _stored(tray.cnfg, desktop=desktop) == value


def test_steps_between_all_pairs_of_sets():
    names = {'color': COLOR, 'grayscale': GRAYSCALE, 'symbolic': SYMBOLIC}
    for old, new in itertools.permutations(names, 2):
        with tempfile.TemporaryDirectory() as folder:
            tray = _Tray(folder, animations=True, stored_before_main=old)
            tray.services('Active', 'Active')
            tray.indicator.shown.clear()
            tray.another_program_sets(new)
            tray.run_timeouts()
            assert [icon for icon, _text in tray.indicator.shown] == (
                _steps(names[old], names[new]) + [names[new]['active']]), (old, new)


def test_steps_leave_out_a_set_that_cannot_be_shown():
    with tempfile.TemporaryDirectory() as folder:
        tray = _Tray(folder, desktop='lxde', animations=True)
        tray.services('Active', 'Inactive')
        tray.indicator.shown.clear()
        tray.another_program_sets('grayscale')
        tray.run_timeouts()
        assert [icon for icon, _text in tray.indicator.shown] == [
            COLOR['active'], COLOR['inactive'], COLOR['undefined'],
            GRAYSCALE['undefined'], GRAYSCALE['inactive'], GRAYSCALE['active'], GRAYSCALE['undefined']]


def test_third_set_chosen_during_the_steps():
    with tempfile.TemporaryDirectory() as folder:
        tray = _Tray(folder, animations=True)
        tray.services('Active', 'Active')
        tray.items['symbolic'].set_active(True)
        for _count in range(8):
            tray.tick()
        assert tray.indicator.icon == SYMBOLIC['inactive']
        tray.items['grayscale'].set_active(True)
        assert len(tray.timeouts) == 1, 'the first steps are cancelled'
        tray.indicator.shown.clear()
        tray.run_timeouts()
        # Starts over from the set last settled on, not the one that was on its way
        assert [icon for icon, _text in tray.indicator.shown] == (
            _steps(COLOR, GRAYSCALE) + [GRAYSCALE['active']])


def test_state_changed_during_the_steps_shows_at_the_end():
    with tempfile.TemporaryDirectory() as folder:
        tray = _Tray(folder, animations=True)
        tray.services('Active', 'Active')
        tray.another_program_sets('symbolic')
        tray.indicator.shown.clear()
        tray.tick()
        tray.tick()
        tray.services('Inactive', 'Inactive')
        assert len(tray.indicator.shown) == 2, 'nothing is drawn over the steps'
        tray.run_timeouts()
        assert [icon for icon, _text in tray.indicator.shown] == (
            _steps(COLOR, SYMBOLIC) + [SYMBOLIC['inactive']])


def test_set_changed_during_the_steps():
    with tempfile.TemporaryDirectory() as folder:
        tray = _Tray(folder, animations=True)
        tray.services('Active', 'Active')
        tray.another_program_sets('symbolic')
        tray.tick()
        tray.tick()
        tray.another_program_sets('auto')           # back to the choice that was shown before
        assert not tray.timeouts and tray.indicator.icon == COLOR['active']
        tray.another_program_sets('symbolic')
        tray.indicator.shown.clear()
        tray.run_timeouts()
        assert [icon for icon, _text in tray.indicator.shown] == _steps(COLOR, SYMBOLIC) + [SYMBOLIC['active']]


def test_steps_end_on_the_right_icon_after_a_problem_and_without_status():
    with tempfile.TemporaryDirectory() as folder:
        tray = _Tray(folder, animations=True)
        tray.services('Active', 'Active')
        tray.another_program_sets('symbolic')
        real_set, calls = tray.indicator.set_icon_full, []

        def fails_once(*args):
            calls.append(args)
            if len(calls) == 2:
                raise RuntimeError('the panel is gone')
            real_set(*args)
        tray.indicator.set_icon_full = fails_once
        tray.run_timeouts()
        assert len(calls) == 3 and tray.indicator.icon == SYMBOLIC['active']
    with tempfile.TemporaryDirectory() as folder:
        tray = _Tray(folder, systemd=False, animations=True)
        tray.another_program_sets('symbolic')
        tray.run_timeouts()
        assert tray.indicator.shown[-1] == (SYMBOLIC['active'], 'Toshy Tray Icon')


def test_no_steps_at_the_start():
    with tempfile.TemporaryDirectory() as folder:
        tray = _Tray(folder, animations=True, stored_before_main='symbolic')
        assert not tray.timeouts and tray.indicator.icon == SYMBOLIC['undefined']
        tray.another_program_sets('color')
        assert len(tray.timeouts) == 1, 'a change after the start'


def test_no_steps_on_lxqt():
    with tempfile.TemporaryDirectory() as folder:
        tray = _Tray(folder, desktop='lxqt', animations=True)
        for icon_set in ('grayscale', 'symbolic', 'color', 'grayscale', 'color'):
            tray.another_program_sets(icon_set)
            assert not tray.timeouts, icon_set
            assert tray.indicator.icon == tray_icons.TRAY_ICON_NAMES[icon_set]['undefined'], icon_set


def test_tray_without_status_keeps_the_active_icon():
    for systemd, systemctl in ((False, '/usr/bin/systemctl'), (True, None), (False, None)):
        with tempfile.TemporaryDirectory() as folder:
            tray = _Tray(folder, systemd=systemd, systemctl=systemctl)
            assert tray.indicator.icon == COLOR['active']
            tray.another_program_sets('symbolic')
            assert tray.indicator.shown[-1] == (SYMBOLIC['active'], 'Toshy Tray Icon')


def test_tray_where_the_symbolic_set_cannot_be_shown():
    with tempfile.TemporaryDirectory() as folder:
        tray = _Tray(folder, desktop='lxde')
        tray.services('Inactive', 'Inactive')
        tray.another_program_sets('symbolic')       # in the preferences app
        assert tray.indicator.icon == COLOR['inactive']
        tray = _Tray(folder, desktop='lxde')        # a start with it stored
        assert tray.indicator.icon == COLOR['undefined']
        assert _stored(tray.cnfg, desktop='lxde') == 'symbolic' and tray.active_values() == ['symbolic']
        assert [value for value, item in tray.items.items() if not item.sensitive] == ['symbolic']
        tray.items['grayscale'].set_active(True)
        tray.run_timeouts()
        assert tray.indicator.icon == GRAYSCALE['undefined'] and _stored(tray.cnfg, desktop='lxde') == 'grayscale'
        assert all(item.sensitive for item in _Tray(folder, desktop='kde').items.values())


def test_choice_for_another_desktop_changes_nothing_here():
    with tempfile.TemporaryDirectory() as folder:
        tray = _Tray(folder, animations=True)
        tray.services('Active', 'Active')
        tray.indicator.shown.clear()
        for desktop, value in (('cosmic', 'grayscale'), ('lxde', 'symbolic'), ('cosmic', 'symbolic')):
            tray.another_program_sets(value, desktop)
            assert tray.active_values() == ['auto'] and not tray.timeouts
        # The same icon and text again, which the indicator library does not pass on to the panel
        assert set(tray.indicator.shown) == {(COLOR['active'], 'Toshy Tray Icon Active')}
        tray.items['grayscale'].set_active(True)
        assert _stored(tray.cnfg, desktop='cosmic') == 'symbolic' == _stored(tray.cnfg, desktop='lxde')
        assert _stored(tray.cnfg) == 'grayscale'


def test_any_set_can_be_chosen_on_cosmic():
    with tempfile.TemporaryDirectory() as folder:
        for value, names in ((None, SYMBOLIC), ('color', COLOR), ('grayscale', GRAYSCALE), ('auto', SYMBOLIC),
                             ('symbolic', SYMBOLIC)):
            tray = _Tray(folder, desktop='cosmic')
            assert all(item.sensitive for item in tray.items.values())
            if value:
                tray.items[value].set_active(True)
                assert _stored(tray.cnfg, desktop='cosmic') == value
                tray = _Tray(folder, desktop='cosmic')      # the next start
            assert tray.indicator.icon == names['undefined'] and tray.active_values() == [value or 'auto']


def test_start_of_the_tray():
    for systemd, systemctl in ((True, '/usr/bin/systemctl'), (True, None), (False, '/usr/bin/systemctl')):
        follows = bool(systemd and systemctl)
        with tempfile.TemporaryDirectory() as folder:
            tray = _Tray(folder, systemd=systemd, systemctl=systemctl)
            assert tray.monitoring == (['services', 'settings'] if follows else ['settings'])
    # The set stored by another program between the making of the icon and main()
    with tempfile.TemporaryDirectory() as folder:
        tray = _Tray(folder, stored_before_main='symbolic')
        assert [icon for icon, _text in tray.indicator.shown] == [COLOR['undefined'], SYMBOLIC['undefined']]
        assert tray.active_values() == ['symbolic']


def test_notifications_keep_the_color_icons():
    """The names given to notifications are plain names, assigned once: the app's icon and two color ones."""
    with open(TRAY_PATH, encoding='utf-8') as tray_file:
        tree = ast.parse(tray_file.read(), TRAY_PATH)
    values = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and node.targets[0].__class__ is ast.Name \
                and node.targets[0].id.startswith('icon_file_'):
            values.setdefault(node.targets[0].id, []).append(ast.literal_eval(node.value))
    assert values == {'icon_file_active': [APP_ICON], 'icon_file_inverse': [COLOR['inactive']],
                      'icon_file_grayscale': [COLOR['undefined']]}


# -------- The preferences app ------------------------------------------------

class _Dropdown:
    def __init__(self):
        self.selected, self.handler = 0, None

    def get_selected(self):
        return self.selected

    def set_selected(self, index):
        self.selected = index
        self.handler(self, None)


def test_preferences_app_refreshes_the_dropdown():
    with open(APP_PATH, encoding='utf-8') as app_file:
        tree = ast.parse(app_file.read(), APP_PATH)
    picked = [node for node in ast.walk(tree)
              if isinstance(node, ast.FunctionDef) and node.name == 'setup_monitoring']
    callbacks, queued = [], []
    monitor = types.SimpleNamespace(start_monitoring=lambda: None)
    scope = {'debug': lambda *args: None, 'runtime': types.SimpleNamespace(is_systemd=False),
             'SettingsMonitor': lambda _cnfg, callback: callbacks.append(callback) or monitor,
             'ServiceMonitor': lambda callback: monitor,
             'GLib': types.SimpleNamespace(idle_add=lambda function: queued.append(function))}
    exec(compile(ast.Module(body=picked, type_ignores=[]), APP_PATH, 'exec'), scope)
    panels = {name: types.SimpleNamespace(load_settings=name, update_theme='theme', update_tray_icon_set='icon set')
              for name in ('settings_panel', 'tools_panel', 'bottom_panel')}
    scope['setup_monitoring'](types.SimpleNamespace(window=types.SimpleNamespace(cnfg=None, **panels)))
    callbacks[0]()
    assert 'icon set' in queued


def test_preferences_app_dropdown():
    with open(PANEL_PATH, encoding='utf-8') as panel_file:
        tree = ast.parse(panel_file.read(), PANEL_PATH)
    wanted = ('on_tray_icon_set_changed', 'update_tray_icon_set')
    picked = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name in wanted]
    scope = {'TRAY_ICON_SETS': tray_icons.TRAY_ICON_SETS, 'debug': lambda *args: None}
    exec(compile(ast.Module(body=picked, type_ignores=[]), PANEL_PATH, 'exec'), scope)
    with tempfile.TemporaryDirectory() as folder:
        _choose(folder, 'cosmic', 'symbolic')
        cnfg = Settings(folder)
        saves = []
        real_save = cnfg.save_settings
        cnfg.save_settings = lambda: (saves.append(cnfg.get_tray_icon_set('kde')), real_save())
        panel = types.SimpleNamespace(cnfg=cnfg, desktop_env='kde', tray_icon_dropdown=_Dropdown(),
                                      _loading=False)
        panel.tray_icon_dropdown.handler = lambda *args: scope['on_tray_icon_set_changed'](panel, *args)
        for index, value in ((3, 'symbolic'), (2, 'grayscale'), (0, 'auto'), (1, 'color')):
            panel.tray_icon_dropdown.set_selected(index)
            assert _stored(cnfg) == value
        assert saves == ['symbolic', 'grayscale', 'auto', 'color']
        panel.tray_icon_dropdown.set_selected(2 ** 32 - 1)      # GTK's "nothing selected"
        assert _stored(cnfg) == 'color'
        assert _stored(cnfg, desktop='cosmic') == 'symbolic'
        cnfg.set_tray_icon_set('kde', 'symbolic')               # changed elsewhere
        scope['update_tray_icon_set'](panel)
        assert panel.tray_icon_dropdown.selected == 3 and len(saves) == 4, 'shown, not saved again'
        cnfg.set_tray_icon_set('cosmic', 'grayscale')
        scope['update_tray_icon_set'](panel)
        assert panel.tray_icon_dropdown.selected == 3, 'a choice for another desktop'


def test_preferences_app_gives_the_panel_its_desktop():
    with open(APP_PATH, encoding='utf-8') as app_file:
        tree = ast.parse(app_file.read(), APP_PATH)
    calls = [ast.unparse(node) for node in ast.walk(tree)
             if isinstance(node, ast.Call) and ast.unparse(node.func) == 'BottomPanel']
    assert calls == ['BottomPanel(self.cnfg, env_ctx.DESKTOP_ENV, self)']


# -------- The icon files -----------------------------------------------------

def test_scripts_install_and_remove_the_icons():
    wanted = {f'{name}.svg' for name in ALL_NAMES + [APP_ICON]}
    with tempfile.TemporaryDirectory(prefix='toshy-tray-icons-') as home:
        program = make_program_dir(os.path.join(home, '.config', 'toshy'))
        for name in ('assets', 'desktop-files', 'scripts'):
            shutil.copytree(os.path.join(SHIPPED_DIR, name), os.path.join(program, name), dirs_exist_ok=True)
        icons_dir = os.path.join(home, '.local', 'share', 'icons', 'hicolor', 'scalable', 'apps')
        os.makedirs(icons_dir)
        for script, expected in (('setup', wanted), ('remove', set())):
            for name in OLD_NAMES:      # left by an earlier version
                open(os.path.join(icons_dir, f'{name}.svg'), 'w').close()
            run = subprocess.run(['bash', os.path.join(program, 'scripts', f'toshy-desktopapps-{script}.sh')],
                                 env={'HOME': home, 'USER': 'someone', 'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'},
                                 cwd=home, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
            assert run.returncode == 0, run.stdout
            assert set(os.listdir(icons_dir)) == expected, script


def _svg_root(name):
    root = ET.parse(os.path.join(ASSETS_DIR, f'{name}.svg')).getroot()
    assert root.tag == f'{SVG}svg', name
    return root


def test_icons_parse_and_have_no_filters():
    for name in ALL_NAMES:
        root = _svg_root(name)
        for element in root.iter():
            tag = element.tag.replace(SVG, '')
            assert tag not in ('filter', 'image', 'foreignObject', 'mask'), (name, tag)
            assert 'filter' not in element.attrib and 'filter' not in element.get('style', ''), (name, tag)


def test_color_and_grayscale_icons_are_opaque():
    """The first thing drawn is the rounded square, over the whole picture, in solid colors."""
    for name in list(COLOR.values()) + list(GRAYSCALE.values()):
        root = _svg_root(name)
        gradients = {element.get('id'): element for element in root.iter(f'{SVG}linearGradient')}
        square = next(child for child in root if child.tag != f'{SVG}linearGradient')
        _x, _y, width, height = root.get('viewBox').split()
        assert square.tag == f'{SVG}rect', (name, square.tag)
        assert width == height and square.get('width') == square.get('height'), name
        # Either all of the picture, or set in by half the width of its solid border
        inset = float(square.get('x', '0'))
        assert float(square.get('y', '0')) == inset and 'transform' not in square.attrib, name
        assert float(square.get('width')) + 2 * inset == float(width), name
        assert inset == 0 or float(square.get('stroke-width')) == 2 * inset, name
        assert HEX_COLOR_RGX.match(square.get('stroke')), name
        assert not [key for element in (root, square) for key in element.attrib
                    if 'opacity' in key or key == 'style'], name
        fill = square.get('fill')
        colors = [fill]
        if fill.startswith('url(#'):
            stops = list(gradients[fill[len('url(#'):-1]])
            assert stops and all(set(stop.attrib) == {'offset', 'stop-color'} for stop in stops), name
            colors = [stop.get('stop-color') for stop in stops]
        assert all(HEX_COLOR_RGX.match(color) for color in colors), (name, colors)


def test_active_color_icon_is_the_app_icon():
    pictures = []
    for name in (APP_ICON, COLOR['active']):
        with open(os.path.join(ASSETS_DIR, f'{name}.svg'), 'rb') as svg_file:
            pictures.append(svg_file.read())
    assert pictures[0] == pictures[1]


def test_png_copies_are_the_same_picture():
    name = 'toshy_app_icon_rainbow_512px.png'
    copies = []
    for folder in (ASSETS_DIR, os.path.join(SHIPPED_DIR, 'toshy_gui', 'resources')):
        with open(os.path.join(folder, name), 'rb') as png_file:
            copies.append(png_file.read())
    assert copies[0] == copies[1] and copies[0].startswith(b'\x89PNG')


# End of file #
