#!/usr/bin/env python3
"""
tests/test_settings_save_changed.py

Settings.save_settings() writes only what this program has changed since it last read or wrote the
values, so a program with an older copy does not undo what another one has just stored. Real
database files, and real processes for two programs that save at the same time.
"""
__version__ = '20261226'

import os
import ast
import sys
import json
import types
import sqlite3
import threading
import subprocess

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

if SHIPPED_DIR not in sys.path:
    sys.path.insert(0, SHIPPED_DIR)
from toshy_common.overlay_context import OverlayFlag    # noqa: E402
from toshy_common.settings_class import Settings        # noqa: E402

TRAY_PATH = os.path.join(SHIPPED_DIR, 'toshy_tray.py')


def _rows(cnfg):
    with sqlite3.connect(cnfg.prefs_db_file_path) as cnxn:
        return dict(cnxn.execute('SELECT name, value FROM config_preferences'))


def _execute(cnfg, query, values=()):
    with sqlite3.connect(cnfg.prefs_db_file_path) as cnxn:
        return cnxn.execute(query, values).fetchall()


def test_older_copy_does_not_undo_a_change(tmp_path):
    early, other = Settings(str(tmp_path)), Settings(str(tmp_path))
    other.forced_numpad = False
    other.optspec_layout = 'ABC'
    other.overlay_mask = OverlayFlag.TERMINAL_ERGO
    other.set_tray_icon_set('kde', 'symbolic')
    other.save_settings()

    # 'early' has not read any of that
    early.multi_lang = True
    early.set_tray_icon_set('gnome', 'color')
    early.save_settings()
    early.gui_theme_mode = 'dark'
    early.save_settings()

    after = Settings(str(tmp_path))
    assert (after.forced_numpad, after.optspec_layout, after.overlay_mask) == (
        False, 'ABC', OverlayFlag.TERMINAL_ERGO)
    assert (after.multi_lang, after.gui_theme_mode) == (True, 'dark')
    assert after.tray_icon_sets == {'kde': 'symbolic', 'gnome': 'color'}


def test_same_setting_the_last_save_wins(tmp_path):
    first, second = Settings(str(tmp_path)), Settings(str(tmp_path))
    for program, layout in ((first, 'ABC'), (second, 'US'), (first, 'Disabled'), (second, 'ABC'), (first, 'US')):
        program.optspec_layout = layout
        program.save_settings()
        assert _rows(first)['optspec_layout'] == layout


def test_first_creation_stores_everything(tmp_path):
    cnfg = Settings(str(tmp_path))
    assert _rows(cnfg) == cnfg._config_preference_rows()
    assert _execute(cnfg, 'SELECT layout_code, variant_code FROM mru_layouts') == [('us', 'default')]


def test_missing_row_is_added_and_unknown_row_is_kept(tmp_path):
    """The database of an older version, or of a newer one"""
    cnfg = Settings(str(tmp_path))
    _execute(cnfg, "DELETE FROM config_preferences WHERE name IN ('start_splash', 'capslock_mode')")
    _execute(cnfg, "INSERT INTO config_preferences VALUES ('from_the_future', 'Perhaps')")
    cnfg = Settings(str(tmp_path))
    assert 'start_splash' not in _rows(cnfg), 'reading stores nothing'
    cnfg.media_arrows_fix = True
    cnfg.save_settings()
    rows = _rows(cnfg)
    assert (rows['start_splash'], rows['capslock_mode'], rows['media_arrows_fix']) == ('True', 'caps_is_caps', 'True')
    assert rows['from_the_future'] == 'Perhaps'


def test_unusable_value_is_replaced_by_the_next_save(tmp_path):
    cnfg = Settings(str(tmp_path))
    _execute(cnfg, "UPDATE config_preferences SET value = 'caps_is_nonsense' WHERE name = 'capslock_mode'")
    cnfg.load_settings()
    cnfg.save_settings()
    assert _rows(cnfg)['capslock_mode'] == 'caps_is_caps'


def test_failed_save_is_still_a_change(tmp_path):
    cnfg = Settings(str(tmp_path))
    _execute(cnfg, "CREATE TRIGGER refuse BEFORE INSERT ON config_preferences WHEN NEW.name = 'multi_lang' "
                    "BEGIN SELECT RAISE(ABORT, 'refused'); END")
    cnfg.forced_numpad = False
    cnfg.multi_lang = True
    with pytest.raises(sqlite3.Error):
        cnfg.save_settings()
    assert _rows(cnfg)['forced_numpad'] == 'True', 'all or nothing'
    _execute(cnfg, 'DROP TRIGGER refuse')
    cnfg.save_settings()
    assert (_rows(cnfg)['forced_numpad'], _rows(cnfg)['multi_lang']) == ('False', 'True')


def test_save_without_a_change_leaves_the_file_alone(tmp_path):
    cnfg = Settings(str(tmp_path))
    with open(cnfg.prefs_db_file_path, 'rb') as db_file:
        before = db_file.read()
    cnfg.save_settings()
    with open(cnfg.prefs_db_file_path, 'rb') as db_file:
        assert db_file.read() == before


def test_layout_is_stored_only_when_it_changed(tmp_path):
    cnfg = Settings(str(tmp_path))
    query = 'SELECT layout_code FROM mru_layouts ORDER BY id'
    for forced_numpad in (False, True, False):
        cnfg.forced_numpad = forced_numpad
        cnfg.save_settings()
    assert _execute(cnfg, query) == [('us',)]
    cnfg.mru_layout = ('de', 'nodeadkeys')
    cnfg.save_settings()
    cnfg.multi_lang = True
    cnfg.save_settings()
    assert _execute(cnfg, query) == [('us',), ('de',)]


def test_load_that_read_before_a_save_reads_again(tmp_path):
    """The observer thread has read the old values when the user changes one twice."""
    cnfg = Settings(str(tmp_path))
    has_read, may_go_on = threading.Event(), threading.Event()

    class HeldLock:
        """The lock, which the load reaches only after the save"""
        def __enter__(self):
            if threading.current_thread() is loader and not has_read.is_set():
                has_read.set()
                assert may_go_on.wait(10)
            real_lock.acquire()

        def __exit__(self, *_error):
            real_lock.release()

    real_lock, cnfg._values_lock = cnfg._values_lock, HeldLock()
    loader = threading.Thread(target=cnfg.load_settings)
    loader.start()
    assert has_read.wait(10)
    cnfg.forced_numpad = False
    cnfg.save_settings()
    may_go_on.set()
    loader.join(10)
    assert not loader.is_alive() and cnfg.forced_numpad is False
    cnfg.forced_numpad = True
    cnfg.save_settings()
    assert _rows(cnfg)['forced_numpad'] == 'True'


def test_load_waiting_for_the_database_does_not_hold_the_lock(tmp_path):
    cnfg = Settings(str(tmp_path))
    blocker = sqlite3.connect(cnfg.prefs_db_file_path, isolation_level=None)
    blocker.execute('BEGIN EXCLUSIVE')
    loader = threading.Thread(target=cnfg._safe_reload)
    loader.start()
    try:
        loader.join(0.3)
        assert loader.is_alive(), 'waits for the database'
        assert cnfg._values_lock.acquire(timeout=0.2)
        cnfg._values_lock.release()
    finally:
        blocker.execute('ROLLBACK')
        blocker.close()
        loader.join(10)
    assert not loader.is_alive()


# -------- Two programs at once -----------------------------------------------

SAVER = """
import sys, json, time, random
sys.path.insert(0, sys.argv[1])
from toshy_common.settings_class import Settings
folder, seed, names = sys.argv[2], int(sys.argv[3]), json.loads(sys.argv[4])
chance = random.Random(seed)
cnfg = Settings(folder)
print('ready', flush=True)
sys.stdin.readline()
for _count in range(25):
    for name in chance.sample(names, chance.choice((1, 1, 2, 3))):
        setattr(cnfg, name, chance.choice((True, False)))
    cnfg.save_settings()
    # Always a pause: without one, the two keep each other from the database on a slow disk
    time.sleep(chance.choice((0.001, 0.004, 0.02)))
print(json.dumps({name: getattr(cnfg, name) for name in names}))
"""


@pytest.mark.parametrize('seeds', [(11, 502), (77, 3), (4096, 911)])
def test_two_programs_saving_at_once(tmp_path, seeds):
    shares = (['forced_numpad', 'multi_lang', 'Enter2Ent_Cmd', 'start_splash'],
              ['media_arrows_fix', 'ST3_in_VSCode', 'gui_dark_theme'])
    Settings(str(tmp_path))
    programs = [
        subprocess.Popen([sys.executable, '-B', '-c', SAVER, SHIPPED_DIR, str(tmp_path), str(seed),
                          json.dumps(names)],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        for names, seed in zip(shares, seeds)]
    try:
        for program in programs:
            assert program.stdout.readline() == 'ready\n'
        for program in programs:
            program.stdin.write('go\n')
            program.stdin.flush()
        wanted = {}
        for program in programs:
            output, _errors = program.communicate(timeout=60)
            assert program.returncode == 0
            wanted.update(json.loads(output.splitlines()[-1]))
    finally:
        for program in programs:
            if program.poll() is None:
                program.kill()
            program.wait()
    after = Settings(str(tmp_path))
    assert {name: getattr(after, name) for name in wanted} == wanted


# -------- The tray -----------------------------------------------------------

class _CheckItem:
    def __init__(self, handler, active):
        self.handler, self.active = handler, active

    def get_active(self):
        return self.active

    def set_active(self, active):
        if active != self.active:
            self.active = active
            self.handler(self)


def _tray_functions(names, scope):
    with open(TRAY_PATH, encoding='utf-8') as tray_file:
        tree = ast.parse(tray_file.read(), TRAY_PATH)
    found = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name in names]
    assert {node.name for node in found} == set(names)
    for node in found:
        node.decorator_list = []        # the functions themselves
    exec(compile(ast.Module(body=found, type_ignores=[]), TRAY_PATH, 'exec'), scope)


def test_tray_item_saves_only_its_own_setting(tmp_path):
    """While the other items do not show yet what another program has changed"""
    cnfg, queue = Settings(str(tmp_path)), []
    scope = {'cnfg': cnfg, 'GLib': types.SimpleNamespace(idle_add=queue.append),
             'set_item_active_thread_safe': lambda item, state=True: item.set_active(state)}
    _tray_functions(('save_prefs_settings', 'load_prefs_submenu_settings'), scope)
    items = {'altgr_on_menu_key': 'altgr_on_menu_key_item', 'forced_numpad': 'forced_numpad_item',
             'media_arrows_fix': 'media_arrows_fix_item', 'multi_lang': 'multi_lang_item',
             'ST3_in_VSCode': 'ST3_in_VSCode_item', 'Enter2Ent_Cmd': 'Enter2Ent_Cmd_item',
             'l_cmd_is_sup_and_cmd': 'l_cmd_is_sup_and_cmd_item', 'l_opt_is_sup_and_opt': 'l_opt_is_sup_and_opt_item',
             'swap_spotlight_and_input': 'swap_spotlight_item'}
    for key, item_name in items.items():
        scope[item_name] = _CheckItem(scope['save_prefs_settings'], getattr(cnfg, key))

    other = Settings(str(tmp_path))
    other.forced_numpad, other.media_arrows_fix, other.swap_spotlight_and_input = False, True, True
    other.save_settings()
    stored = _rows(other)

    scope['load_prefs_submenu_settings']()      # three items change, one after the other
    assert _rows(cnfg) == stored and not queue, 'showing the change saves nothing'
    assert {key for key, item_name in items.items() if scope[item_name].active != getattr(cnfg, key)} == set()

    other.forced_numpad = True
    other.save_settings()
    cnfg.load_settings()                        # read by the observer, not shown yet
    scope['multi_lang_item'].set_active(True)   # the user's click
    assert _rows(cnfg) == {**stored, 'forced_numpad': 'True', 'multi_lang': 'True'}


# End of file #
