#!/usr/bin/env python3
"""
toshy_common/spotlight_input/spli_resolver.py

Resolution for the Spotlight/input-switching slots: live readers over
static defaults via the shared tiering, with standard DT-context logging.
"""
__version__ = '20261229'

from toshy_common.shortcut_detect import (
    SOURCE_DEFAULTS_TABLE,
    log_resolution,
    resolve_slot_tiers,
    validate_combos,
)
from toshy_common.spotlight_input.spli_defaults import (
    INPUT_DEFAULTS_DCT,
    LAUNCHER_CUTEFISH_COMPOSITOR,
    LAUNCHER_DEFAULTS_DCT,
    LAUNCHER_GNOME_PRE45,
    LAUNCHER_KDE4,
    LAUNCHER_LXQT_WAYLAND_DCT,
    SLOT_LAUNCHER_UI,
    SLOT_NAMES,
)
from toshy_common.spotlight_input.spli_readers import (
    READERS_DCT,
    read_cutefish,
    read_lxqt,
    read_mate_distro_menu,
)

# MATE's Wayland compositors: mintMenu and Brisk Menu grab their hotkey
# through X11, so the distro menu hotkey does not apply under these.
MATE_WAYLAND_WINDOW_MGRS = ('polo', 'wayfire')


def _defaults_for(env_ctx) -> dict:
    table_dct = dict(INPUT_DEFAULTS_DCT.get(env_ctx.DESKTOP_ENV, {}))
    launcher_combo = LAUNCHER_DEFAULTS_DCT.get(env_ctx.DESKTOP_ENV)
    if env_ctx.DESKTOP_ENV == 'gnome':
        try:
            if env_ctx.DE_MAJ_VER is not None and int(env_ctx.DE_MAJ_VER) < 45:
                launcher_combo = LAUNCHER_GNOME_PRE45
        except (TypeError, ValueError):
            pass
    if env_ctx.DESKTOP_ENV == 'kde' and str(env_ctx.DE_MAJ_VER) == '4':
        launcher_combo = LAUNCHER_KDE4
    if env_ctx.DESKTOP_ENV == 'lxqt' and env_ctx.SESSION_TYPE == 'wayland':
        launcher_combo = LAUNCHER_LXQT_WAYLAND_DCT.get(env_ctx.WINDOW_MGR, launcher_combo)
    if env_ctx.WINDOW_MGR == 'cutefish-compositor':
        launcher_combo = LAUNCHER_CUTEFISH_COMPOSITOR
    if launcher_combo:
        table_dct[SLOT_LAUNCHER_UI] = launcher_combo
    return table_dct


def resolve_outputs(env_ctx, combo_fn=None) -> dict:
    """env_ctx: the EnvironmentContext in effect (DESKTOP_ENV, DE_MAJ_VER,
    WINDOW_MGR, DISTRO_ID and SESSION_TYPE are read; the last three may be
    None when not known). LXQt's shortcut file counts only off Wayland. On
    MATE off Polo and Wayfire (Marco, or a window manager not known), Mint
    and Ubuntu prefer the live menu hotkey over the Run dialog key.
    combo_fn: the keymapper's combo parser (C), when the caller has it;
    resolved combos it rejects are downgraded to unresolved (loudly)
    before the resolution log is written."""
    # Compare in lower case with surrounding spaces removed; None becomes ''.
    env_ctx = env_ctx.replace(
        DESKTOP_ENV=(env_ctx.DESKTOP_ENV or '').strip().lower(),
        WINDOW_MGR=(env_ctx.WINDOW_MGR or '').strip().lower(),
        DISTRO_ID=(env_ctx.DISTRO_ID or '').strip().lower(),
        SESSION_TYPE=(env_ctx.SESSION_TYPE or '').strip().lower())

    reader_fn = READERS_DCT.get(env_ctx.DESKTOP_ENV)
    live_dct = reader_fn(env_ctx.DE_MAJ_VER) if reader_fn else {}
    if env_ctx.DESKTOP_ENV == 'mate' and env_ctx.WINDOW_MGR not in MATE_WAYLAND_WINDOW_MGRS:
        live_dct.update(read_mate_distro_menu(env_ctx.DISTRO_ID))
    if env_ctx.DESKTOP_ENV == 'lxqt' and env_ctx.SESSION_TYPE != 'wayland':
        live_dct = read_lxqt()
    if env_ctx.WINDOW_MGR == 'cutefish-compositor':
        live_dct = read_cutefish()
    table_dct = _defaults_for(env_ctx)

    results_dct = resolve_slot_tiers(SLOT_NAMES, live_dct, table_dct, SOURCE_DEFAULTS_TABLE)

    if combo_fn is not None:
        validate_combos(results_dct, combo_fn, 'SPOTL')

    log_resolution('SPOTL',
                    f"Spotlight/input shortcuts for '{env_ctx.DESKTOP_ENV or 'unknown DE'}'",
                    results_dct, live_dct, SOURCE_DEFAULTS_TABLE)
    return results_dct

# End of file #
