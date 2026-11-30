#!/usr/bin/env python3
"""
toshy_common/spotlight_input/spli_resolver.py

Resolution for the Spotlight/input-switching slots: live readers over
static defaults via the shared tiering, with standard DT-context logging.
"""
__version__ = '20261129'

from toshy_common.shortcut_detect import (
    SOURCE_DEFAULTS_TABLE,
    log_resolution,
    resolve_slot_tiers,
    validate_combos,
)
from toshy_common.spotlight_input.spli_defaults import (
    INPUT_DEFAULTS_DCT,
    LAUNCHER_DEFAULTS_DCT,
    LAUNCHER_GNOME_PRE45,
    LAUNCHER_MATE_POLO,
    SLOT_LAUNCHER_UI,
    SLOT_NAMES,
)
from toshy_common.spotlight_input.spli_readers import READERS_DCT, read_mate_polo


def _is_mate_polo(desktop_env_str: str, window_mgr_str: str) -> bool:
    return desktop_env_str == 'mate' and window_mgr_str == 'polo'


def _defaults_for(desktop_env_str: str, de_maj_ver, window_mgr_str: str = '') -> dict:
    table_dct = dict(INPUT_DEFAULTS_DCT.get(desktop_env_str, {}))
    launcher_combo = LAUNCHER_DEFAULTS_DCT.get(desktop_env_str)
    if desktop_env_str == 'gnome':
        try:
            if de_maj_ver is not None and int(de_maj_ver) < 45:
                launcher_combo = LAUNCHER_GNOME_PRE45
        except (TypeError, ValueError):
            pass
    if _is_mate_polo(desktop_env_str, window_mgr_str):
        launcher_combo = LAUNCHER_MATE_POLO
    if launcher_combo:
        table_dct[SLOT_LAUNCHER_UI] = launcher_combo
    return table_dct


def resolve_outputs(desktop_env_str: str, de_maj_ver=None, combo_fn=None,
                    window_mgr=None) -> dict:
    """combo_fn: the keymapper's combo parser (C), when the caller has it;
    resolved combos it rejects are downgraded to unresolved (loudly)
    before the resolution log is written.
    window_mgr: WINDOW_MGR from the environment, when known; selects the
    launcher reader and default for MATE on Polo."""
    desktop_env_str = (desktop_env_str or '').strip().lower()
    window_mgr_str = (window_mgr or '').strip().lower()

    if _is_mate_polo(desktop_env_str, window_mgr_str):
        live_dct = read_mate_polo()
    else:
        reader_fn = READERS_DCT.get(desktop_env_str)
        live_dct = reader_fn(de_maj_ver) if reader_fn else {}
    table_dct = _defaults_for(desktop_env_str, de_maj_ver, window_mgr_str)

    results_dct = resolve_slot_tiers(SLOT_NAMES, live_dct, table_dct, SOURCE_DEFAULTS_TABLE)

    if combo_fn is not None:
        validate_combos(results_dct, combo_fn, 'SPOTL')

    log_resolution('SPOTL',
                    f"Spotlight/input shortcuts for '{desktop_env_str or 'unknown DE'}'",
                    results_dct, live_dct, SOURCE_DEFAULTS_TABLE)
    return results_dct

# End of file #
