#!/usr/bin/env python3
"""
toshy_common/screenshots/sshot_keymaps.py

Keymap construction layer for macOS-shape screenshot shortcuts.

The config file calls setup_screenshot_keymaps() once, passing in the
config-API callables (keymap, C, immediately, sleep) along with the
desktop environment info and the 'when' condition. This module resolves
the output combos (via the resolver module), builds the flat detected-
shortcut keymap plus the 4-then-Space window-shift nested keymap(s), and
registers them through the injected keymap() function.

Architecture note: toshy_common must not import xwaykeyz; the config file
is the only legitimate bridge. Injecting the config-API callables
preserves that rule while letting all the complicated parts live here
instead of in the config. The config passes its own globals() as the
injection carrier; this module extracts exactly these names from it:

    keymap, C, immediately        (required config-API objects)
    sleep                         (required only for window_shift_esc_first)
    DESKTOP_ENV, DE_MAJ_VER       (environment info)

Registration order note: keymap matching returns on the first registered
keymap containing a combo, so the config must call this function ABOVE
any keymap that still binds the same input combos (or those static
entries should be removed).

Typical config usage (the entire config-side footprint):

    from toshy_common.screenshots import setup_screenshot_keymaps

    setup_screenshot_keymaps(globals(), when = lambda ctx: ...)
"""
__version__ = '20261225'


from toshy_common.env_context import EnvironmentContext
from toshy_common.logger import debug
from toshy_common.screenshots.sshot_defaults import (
    SLOT_AREA_TO_CLIPBOARD,
    SLOT_AREA_TO_FILE,
    SLOT_FULLSCREEN_TO_CLIPBOARD,
    SLOT_FULLSCREEN_TO_FILE,
    SLOT_INTERACTIVE_UI,
    SLOT_WINDOW_TO_CLIPBOARD,
    SLOT_WINDOW_TO_FILE,
    CMD_FALLBACKS_DCT,
    CMD_OVERRIDES_DCT,
)
from toshy_common.shortcut_detect import (
    STATUS_RESOLVED,
    make_cmd_fallback_fn,
    validate_combos,
)
from toshy_common.screenshots.sshot_resolver import resolve_outputs


# Default macOS-shape input combos, expressed in the keymap's post-modmap
# world. Modifier spelling follows the config file's macOS-style ordering
# convention (Shift, Fn, Ctrl, Alt, Cmd), translated to logical
# identities: Shift, [Super or LC], Alt, RC.
#
# Values are LISTS of spellings: physical Ctrl has a dual post-modmap
# identity (Super in GUI contexts, LC in terminal contexts), so the
# clipboard-variant slots carry both spellings. Both cohabit in the same
# keymap safely because the modmaps make the spellings context-disjoint:
# the wrong-context entry is simply unreachable.
#
# The window slots have no direct inputs (macOS window capture is the
# 4-then-Space sequence, handled by the nested keymaps below).
DEFAULT_INPUT_COMBOS_DCT = {
    SLOT_FULLSCREEN_TO_FILE:        ['Shift-RC-3'],
    SLOT_AREA_TO_FILE:              ['Shift-RC-4'],
    SLOT_INTERACTIVE_UI:            ['Shift-RC-5'],
    SLOT_FULLSCREEN_TO_CLIPBOARD:   ['Shift-Super-RC-3', 'Shift-LC-RC-3'],
    SLOT_AREA_TO_CLIPBOARD:         ['Shift-Super-RC-4', 'Shift-LC-RC-4'],
}

# The 4-then-Space function shift pairs an area slot (nested keymap
# trigger, emitted immediately) with its window sibling (emitted on the
# Space continuation).
_WINDOW_SHIFT_PAIRS_LST = [
    (SLOT_AREA_TO_FILE,         SLOT_WINDOW_TO_FILE),
    (SLOT_AREA_TO_CLIPBOARD,    SLOT_WINDOW_TO_CLIPBOARD),
]

# Space continuation is bound bare, with Shift held, and with the full
# original trigger chord still held (derived per trigger spelling below),
# mirroring macOS where the toggle works mid-hold.
_SPACE_VARIANTS_BASE_LST = ['Space', 'Shift-Space']

# Outlets pass through to the DE overlay and disarm the nested keymap,
# so cancel (Esc) and confirm (Enter) never cost a keystroke.
_OUTLET_KEYS_LST = ['Esc', 'Enter']

_ESC_FIRST_DELAY_SEC = 0.2

# DEs whose area-capture overlay must be dismissed (Esc + pause) before
# the window shortcut works. Live-tested:
# - KDE (2026-08): emitting the window shortcut with Spectacle's region
#   overlay up completes/saves instead of shifting capture mode.
# - Cinnamon/Mint 22.3 (2026-08): gnome-screenshot's area crosshair does
#   not mode-shift on the window shortcut, and a second gnome-screenshot
#   invocation does not replace the first (no single-instance behavior).
# From the source, not live-tested:
# - Deepin: the area overlay closes on Esc.
# - niri: its screenshot binds are ignored while the screenshot UI is open.
_ESC_FIRST_DESKTOP_ENVS = frozenset(
    {'kde', 'plasma', 'cinnamon', 'dde', 'deepin', 'niri'})


def _require_callable(name_str: str, obj):
    if callable(obj):
        return
    raise ValueError(
        f'setup_screenshot_keymaps() requires the config-API callable '
        f'{name_str!r}; got {obj!r}. Pass the config globals() in.')


def setup_screenshot_keymaps(config_globals_dct: dict, *, when=None,
                                input_combos_dct=None,
                                enable_window_shift=True,
                                window_shift_esc_first=None,
                                enable_command_fallbacks=True,
                                results_dct=None) -> 'list':
    """Build and register screenshot keymaps for the current desktop
    environment. Returns the list of registered keymap objects.

    config_globals_dct: the config file's globals(), carrying the
    config-API objects (keymap, C, immediately, sleep) and environment
    info (DESKTOP_ENV, DE_MAJ_VER) under their usual names.
    when: conditional applied to every registered keymap.
    input_combos_dct: optional replacement for DEFAULT_INPUT_COMBOS_DCT.
    enable_window_shift: build 4-then-Space nested keymaps when both legs
    of a pair resolve.
    window_shift_esc_first: emit Esc + delay before the window shortcut
    on the Space continuation. None (default) applies the library's
    per-DE knowledge automatically; True/False forces it either way.
    enable_command_fallbacks: for slots with no native binding to emit,
    bind curated tool-launch commands from the library's per-DE table
    (e.g. Cinnamon's interactive UI). False disables all command
    execution.
    results_dct: pre-resolved slot results (from resolve_outputs) to use
    instead of resolving internally; lets diagnostics resolve once and
    reuse, avoiding duplicated resolution logging."""
    required_names_lst = ['keymap', 'C', 'immediately']
    missing_names_lst = [name for name in required_names_lst
                            if config_globals_dct.get(name) is None]
    if missing_names_lst:
        missing_names_str = ', '.join(missing_names_lst)
        raise ValueError(
            f'setup_screenshot_keymaps() could not find required config-API '
            f'name(s) in the provided namespace: {missing_names_str}. '
            f'Pass the config globals() as the first argument.')

    keymap      = config_globals_dct['keymap']
    C           = config_globals_dct['C']
    immediately = config_globals_dct['immediately']
    sleep       = config_globals_dct.get('sleep')

    _require_callable('keymap', keymap)
    _require_callable('C', C)

    # The config's bare names hold the values in effect after its OVERRIDE_ handling.
    env_ctx = EnvironmentContext.from_mapping(config_globals_dct)
    if env_ctx.DESKTOP_ENV is None:
        raise ValueError(
            'setup_screenshot_keymaps() needs DESKTOP_ENV in the provided '
            'namespace. Pass the config globals() as the first argument.')

    desktop_env_norm = (env_ctx.DESKTOP_ENV or '').strip().lower()

    if window_shift_esc_first is None:
        window_shift_esc_first = desktop_env_norm in _ESC_FIRST_DESKTOP_ENVS
    if window_shift_esc_first:
        _require_callable('sleep', sleep)

    if input_combos_dct is None:
        input_combos_dct = DEFAULT_INPUT_COMBOS_DCT

    if results_dct is None:
        results_dct = resolve_outputs(env_ctx, combo_fn=C)
    else:
        # Pre-resolved results (diagnostics path) have not met C() yet.
        validate_combos(results_dct, C, 'SSHOT')

    def _resolved_combo(slot_name: str) -> 'str | None':
        result = results_dct.get(slot_name)
        if result is None or result.status != STATUS_RESOLVED:
            return None
        return result.combo

    de_cmd_overrides_dct = CMD_OVERRIDES_DCT.get(desktop_env_norm, {})

    def _slot_output_action(slot_name: str):
        """Output for a slot with override precedence: command override
        wins over native combo; returns a callable, a combo string, or
        None when neither is available."""
        if enable_command_fallbacks:
            override_candidates_lst = de_cmd_overrides_dct.get(slot_name)
            if override_candidates_lst:
                return make_cmd_fallback_fn(override_candidates_lst)
        return _resolved_combo(slot_name)

    registered_lst = []
    shifted_area_slots_lst = []

    # Nested 4-then-Space keymaps first, so their triggers win over the
    # same combos in the flat keymap (which then excludes them anyway).
    if enable_window_shift:
        for area_slot, window_slot in _WINDOW_SHIFT_PAIRS_LST:
            trigger_spellings_lst   = input_combos_dct.get(area_slot)
            area_combo              = _resolved_combo(area_slot)
            window_action           = _slot_output_action(window_slot)
            if not trigger_spellings_lst or not area_combo or window_action is None:
                continue

            # One keymap per pair; one trigger entry per spelling, each
            # with a FRESH nested dict (wrap_keymap wraps dict values per
            # key, so sharing one dict across triggers is avoided).
            pair_mappings_dct = {}
            for trigger_spelling in trigger_spellings_lst:

                if callable(window_action):
                    window_payload = window_action
                else:
                    window_payload = C(window_action)
                if window_shift_esc_first:
                    space_action = [C('Esc'), sleep(_ESC_FIRST_DELAY_SEC), window_payload]
                else:
                    space_action = window_payload

                # Held-chord Space variant derived from this trigger's own
                # spelling: replace the trailing key with Space.
                held_variant = trigger_spelling.rsplit('-', 1)[0] + '-Space'

                nested_dct = {immediately: C(area_combo)}
                for space_variant in _SPACE_VARIANTS_BASE_LST + [held_variant]:
                    nested_dct[C(space_variant)] = space_action
                for outlet_key in _OUTLET_KEYS_LST:
                    nested_dct[C(outlet_key)] = C(outlet_key)

                pair_mappings_dct[C(trigger_spelling)] = nested_dct

            km = keymap(
                f'Screenshots: 4-then-Space window shift ({area_slot})',
                pair_mappings_dct,
                when=when)
            registered_lst.append(km)
            shifted_area_slots_lst.append(area_slot)

    # Flat keymap for the remaining slots with resolved outputs, plus
    # curated command fallbacks for slots with no native binding at all.
    de_cmd_fallbacks_dct = CMD_FALLBACKS_DCT.get(desktop_env_norm, {})
    flat_mappings_dct = {}
    for slot_name, input_spellings_lst in input_combos_dct.items():
        if slot_name in shifted_area_slots_lst:
            continue
        output_action = _slot_output_action(slot_name)
        if callable(output_action):
            for input_spelling in input_spellings_lst:
                flat_mappings_dct[C(input_spelling)] = output_action
            cmds_str = ' | '.join(' '.join(cmd_lst) for cmd_lst in output_action.cmd_candidates_lst)
            debug(f"SSHOT: Slot '{slot_name}' output overridden with command "
                    f'(first found on PATH): {cmds_str}', ctx='DT')
            continue
        output_combo = output_action
        if output_combo is None:
            if not enable_command_fallbacks:
                continue
            cmd_candidates_lst = de_cmd_fallbacks_dct.get(slot_name)
            if not cmd_candidates_lst:
                continue
            fallback_fn = make_cmd_fallback_fn(cmd_candidates_lst)
            for input_spelling in input_spellings_lst:
                flat_mappings_dct[C(input_spelling)] = fallback_fn
            cmds_str = ' | '.join(' '.join(cmd_lst) for cmd_lst in cmd_candidates_lst)
            debug(f"SSHOT: Slot '{slot_name}' has no native binding; using command "
                    f'fallback (first found on PATH): {cmds_str}', ctx='DT')
            continue
        for input_spelling in input_spellings_lst:
            flat_mappings_dct[C(input_spelling)] = C(output_combo)

    if flat_mappings_dct:
        km = keymap('Screenshots: detected shortcuts', flat_mappings_dct, when=when)
        registered_lst.append(km)

    return registered_lst

# End of file #
