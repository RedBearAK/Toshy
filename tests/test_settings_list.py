#!/usr/bin/env python3
"""
tests/test_settings_list.py

Settings.get_settings_list(): the list that load_settings() compares to see a change.
"""
__version__ = '20261226'

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

if SHIPPED_DIR not in sys.path:
    sys.path.insert(0, SHIPPED_DIR)
from toshy_common.settings_class import Settings    # noqa: E402


def test_list_does_not_hold_earlier_lists(tmp_path):
    cnfg = Settings(str(tmp_path))
    for _reload in range(3):
        cnfg.load_settings()
    names = [name for name, _value in cnfg.get_settings_list()]
    assert 'current_settings' not in names and 'last_settings' not in names
    assert 'forced_numpad' in names and 'mru_layout' in names


def test_reload_sees_a_change_only_when_there_is_one(tmp_path):
    cnfg = Settings(str(tmp_path))
    cnfg.save_settings()
    cnfg.load_settings()
    seen_list = cnfg.last_settings
    cnfg.load_settings()
    assert cnfg.last_settings is seen_list

    other_program = Settings(str(tmp_path))
    other_program.multi_lang = not other_program.multi_lang
    other_program.save_settings()
    cnfg.load_settings()
    assert cnfg.last_settings is not seen_list
    assert dict(cnfg.last_settings)['multi_lang'] == other_program.multi_lang


# End of file #
