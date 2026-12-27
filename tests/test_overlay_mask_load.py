#!/usr/bin/env python3
"""
tests/test_overlay_mask_load.py

Settings.load_settings() takes the stored overlay mask as it is, except for a child flag whose
parent is off. Only a switch in this program turns a child on together with its parent.
"""
__version__ = '20261226'

import os
import sys
import sqlite3

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

if SHIPPED_DIR not in sys.path:
    sys.path.insert(0, SHIPPED_DIR)
from toshy_common.overlay_context import OVL_DEPENDENCIES, OVL_PRESET_FULL, OverlayFlag     # noqa: E402
from toshy_common.settings_class import Settings    # noqa: E402

PAIRS = [pytest.param(parent, child, id=child.name) for child, parent in OVL_DEPENDENCIES.items()]


def _stored_mask(cnfg):
    with sqlite3.connect(cnfg.prefs_db_file_path) as db_connection:
        query = "SELECT value FROM config_preferences WHERE name = 'overlay_mask'"
        return OverlayFlag(int(db_connection.execute(query).fetchone()[0]))


def _store_mask(cnfg, mask):
    """What another program's save leaves in the database"""
    with sqlite3.connect(cnfg.prefs_db_file_path) as db_connection:
        db_connection.execute("UPDATE config_preferences SET value = ? WHERE name = 'overlay_mask'",
                                (str(int(mask)),))


@pytest.mark.parametrize('parent, child', PAIRS)
def test_two_outside_saves_survive_a_save_here(tmp_path, parent, child):
    other_program = Settings(str(tmp_path))
    other_program.overlay_mask = other_program.overlay_mask & ~parent
    other_program.save_settings()
    cnfg = Settings(str(tmp_path))
    assert not cnfg.overlay_mask & (parent | child)

    other_program.overlay_mask = other_program.overlay_mask | parent
    other_program.save_settings()
    other_program.overlay_mask = other_program.overlay_mask & ~child
    other_program.save_settings()
    chosen_mask = OVL_PRESET_FULL & ~child
    assert _stored_mask(cnfg) == chosen_mask

    cnfg.load_settings()                # both saves seen at once
    assert cnfg.overlay_mask == chosen_mask
    cnfg.multi_lang = not cnfg.multi_lang
    cnfg.save_settings()
    assert _stored_mask(cnfg) == chosen_mask


@pytest.mark.parametrize('parent, child', PAIRS)
def test_stored_child_without_its_parent_is_loaded_as_off(tmp_path, parent, child):
    cnfg = Settings(str(tmp_path))
    _store_mask(cnfg, child | OverlayFlag.TERMINAL_ERGO | OverlayFlag.USER_FLAG_D)
    cnfg.load_settings()
    assert cnfg.overlay_mask == OverlayFlag.TERMINAL_ERGO | OverlayFlag.USER_FLAG_D
    assert isinstance(cnfg.overlay_mask, OverlayFlag)


@pytest.mark.parametrize('parent, child', PAIRS)
def test_a_switch_here_still_brings_the_child_along(tmp_path, parent, child):
    cnfg = Settings(str(tmp_path))
    _store_mask(cnfg, OverlayFlag.TERMINAL_ERGO)
    cnfg.load_settings()
    cnfg.overlay_mask = cnfg.overlay_mask | parent
    assert cnfg.overlay_mask == OverlayFlag.TERMINAL_ERGO | parent | child
    cnfg.overlay_mask = cnfg.overlay_mask & ~child
    assert cnfg.overlay_mask == OverlayFlag.TERMINAL_ERGO | parent
    cnfg.overlay_mask = cnfg.overlay_mask & ~parent
    assert cnfg.overlay_mask == OverlayFlag.TERMINAL_ERGO


# End of file #
