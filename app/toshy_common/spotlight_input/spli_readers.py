#!/usr/bin/env python3
"""
toshy_common/spotlight_input/spli_readers.py

Per-DE readers for launcher and input-source-switching shortcuts. Thin
domain wrappers over toshy_common.shortcut_detect mechanics.
"""
__version__ = '20261229'

import os
import json

from toshy_common import cutefish_shortcuts
from toshy_common.logger import debug, error
from toshy_common.shortcut_detect import (
    STATUS_DISABLED,
    STATUS_RESOLVED,
    keyname_from_keysym,
    normalize_gtk_accel,
    read_gsettings_family,
    read_kde_component,
)
from toshy_common.shortcut_detect.sc_det_gsettings import (
    gsettings_get,
    parse_gvariant_accel_value,
)
from toshy_common.shortcut_detect.sc_det_cosmic import read_cosmic_shortcuts
from toshy_common.shortcut_detect.sc_det_lxqt import read_lxqt_panel_action
from toshy_common.shortcut_detect.sc_det_spices import read_spices_setting
from toshy_common.shortcut_detect.sc_det_wm_binds import (
    default_taken_result,
    read_hyprland_binds,
    read_i3_binds,
    read_niri_binds,
    read_sway_binds,
)
from toshy_common.spotlight_input.spli_defaults import (
    LAUNCHER_DEFAULTS_DCT,
    SLOT_INPUT_SWITCH_LAST,
    SLOT_INPUT_SWITCH_NEXT,
    SLOT_INPUT_SWITCH_PREV,
    SLOT_LAUNCHER_UI,
)
from toshy_common.spotlight_input.spli_launcher_cmds import pick_launcher_bind


# KDE: layout switcher + krunner live in kglobalshortcutsrc.
# Section and action names confirmed against a real Plasma 6 file.
_KDE_SWITCHER_SECTIONS_LST = ['[KDE Keyboard Layout Switcher]']
_KDE_SWITCHER_ACTION_SLOT_DCT = {
    'Switch to Last-Used Keyboard Layout':  SLOT_INPUT_SWITCH_LAST,
    'Switch to Next Keyboard Layout':       SLOT_INPUT_SWITCH_NEXT,
}
_KDE_KRUNNER_SECTIONS_LST = [
    '[org.kde.krunner.desktop]',
    '[services][org.kde.krunner.desktop]',
]
_KDE_KRUNNER_ACTION_SLOT_DCT = {
    '_launch':                              SLOT_LAUNCHER_UI,
    'RunCommand':                           SLOT_LAUNCHER_UI,
}


def read_kde(de_maj_ver=None) -> dict:
    """de_maj_ver is the Plasma major, needed for Qt 5 vs 6 key naming."""
    results_dct = read_kde_component(
        _KDE_SWITCHER_SECTIONS_LST, _KDE_SWITCHER_ACTION_SLOT_DCT,
        plasma_maj_ver=de_maj_ver)
    results_dct.update(read_kde_component(
        _KDE_KRUNNER_SECTIONS_LST, _KDE_KRUNNER_ACTION_SLOT_DCT,
        plasma_maj_ver=de_maj_ver))
    return results_dct


# GNOME: input switching in the WM keybindings schema. The launcher
# (Overview) shortcut is a two-tier chain: Toshy setup disables mutter's
# modifier-only 'overlay-key' and binds gnome-shell's 'toggle-overview'
# instead (verified: org.gnome.shell.keybindings::toggle-overview, type
# 'as', upstream default [] -- so the Toshy-set binding is what a live
# read finds). 'overlay-key' (org.gnome.mutter, type 's', upstream
# default 'Super') is the fallback for non-Toshy-configured systems.
# Both unset on a readable system is a loud error: the Overview is the
# main Spotlight equivalent on GNOME and nothing can be emitted for it.
_GNOME_WM_SCHEMA = 'org.gnome.desktop.wm.keybindings'
_GNOME_WM_SLOT_KEY_DCT = {
    SLOT_INPUT_SWITCH_NEXT:     'switch-input-source',
    SLOT_INPUT_SWITCH_PREV:     'switch-input-source-backward',
}
_GNOME_SHELL_KB_SCHEMA  = 'org.gnome.shell.keybindings'
_GNOME_MUTTER_SCHEMA    = 'org.gnome.mutter'

# GNOME Classic has no Overview in upstream 3.34 to 45, nor in Red Hat's 3.28
# and 3.32 (CentOS 7, RHEL 8), so its Applications menu is the launcher there.
# The mode's own file says whether it has one. The menu's key is in the
# apps-menu extension's schema since 41, and in the WM keybindings before.
_GNOME_CLASSIC_MODE_FILE = 'gnome-shell/modes/classic.json'
_GNOME_CLASSIC_MENU_KEYS = (
    ('org.gnome.shell.extensions.apps-menu',    'apps-menu-toggle-menu'),
    (_GNOME_WM_SCHEMA,                          'panel-main-menu'),
)


def _is_classic_without_overview() -> bool:
    # The same variables, in the same order, as the desktop detection in env_context.
    session_name = (os.environ.get('XDG_CURRENT_DESKTOP') or
                    os.environ.get('XDG_SESSION_DESKTOP') or
                    os.environ.get('DESKTOP_SESSION') or '')
    if 'gnome-classic' not in session_name.casefold():
        return False
    data_dirs = os.environ.get('XDG_DATA_DIRS') or '/usr/local/share:/usr/share'
    for data_dir in data_dirs.split(':'):
        if not os.path.isabs(data_dir):
            continue
        try:
            with open(os.path.join(data_dir, _GNOME_CLASSIC_MODE_FILE), encoding='utf-8') as file_obj:
                mode_dct = json.load(file_obj)
        except (OSError, ValueError):
            continue
        return isinstance(mode_dct, dict) and mode_dct.get('hasOverview') is False
    return False


def _read_gnome_classic_menu() -> dict:
    for schema_str, key_str in _GNOME_CLASSIC_MENU_KEYS:
        results_dct = read_gsettings_family(
            schema_str, {SLOT_LAUNCHER_UI: key_str},
            notes_dct={SLOT_LAUNCHER_UI: f'GNOME Classic {key_str} (no Overview in this session)'})
        if results_dct:
            return results_dct
    return {}


def _read_gnome_launcher() -> dict:
    toggle_raw = gsettings_get(_GNOME_SHELL_KB_SCHEMA, 'toggle-overview')
    if toggle_raw is not None:
        status, raw_accel = parse_gvariant_accel_value(toggle_raw)
        if status == STATUS_RESOLVED:
            combo_str = normalize_gtk_accel(raw_accel)
            if combo_str is not None:
                return {SLOT_LAUNCHER_UI: (
                    STATUS_RESOLVED, combo_str, raw_accel,
                    'gnome-shell toggle-overview')}
            error(f'SPOTL: Could not parse toggle-overview value '
                    f'{raw_accel!r}; trying overlay-key fallback', ctx='DT')

    overlay_raw = gsettings_get(_GNOME_MUTTER_SCHEMA, 'overlay-key')
    if overlay_raw is not None:
        status, raw_accel = parse_gvariant_accel_value(overlay_raw)
        if status == STATUS_RESOLVED:
            combo_str = normalize_gtk_accel(raw_accel)
            if combo_str is not None:
                return {SLOT_LAUNCHER_UI: (
                    STATUS_RESOLVED, combo_str, overlay_raw,
                    'mutter overlay-key (fallback; toggle-overview unset)')}

    if toggle_raw is not None or overlay_raw is not None:
        # gsettings works but neither shortcut is bound: successful read
        # of "nothing", reported as DISABLED so the static defaults table
        # cannot paper over it with a combo nothing is listening for.
        error("SPOTL: Could not resolve a shortcut for the GNOME Overview: "
                "'toggle-overview' (org.gnome.shell.keybindings) and "
                "'overlay-key' (org.gnome.mutter) are both unset/disabled. "
                'Toshy setup normally binds toggle-overview; without either, '
                'the Cmd+Space launcher remap has nothing to emit.', ctx='DT')
        return {SLOT_LAUNCHER_UI: (
            STATUS_DISABLED, None, '',
            'no Overview shortcut bound; see journal')}

    return {}


def read_gnome(de_maj_ver=None) -> dict:
    results_dct = read_gsettings_family(_GNOME_WM_SCHEMA, _GNOME_WM_SLOT_KEY_DCT)
    if _is_classic_without_overview():
        results_dct.update(_read_gnome_classic_menu())
    else:
        results_dct.update(_read_gnome_launcher())
    return results_dct


# Cinnamon: input switching via Muffin WM keybindings schema (key names
# verified in cinnamon-settings KeybindingTable.py, 6.6.9); launcher via
# the menu applet's Spices 'overlay-key' setting (settings-schema.json
# default 'Super_L::Super_R', '::' separates alternate bindings).
_CINNAMON_WM_SCHEMA = 'org.cinnamon.desktop.keybindings.wm'
_CINNAMON_WM_SLOT_KEY_DCT = {
    SLOT_INPUT_SWITCH_NEXT:     'switch-input-source',
    SLOT_INPUT_SWITCH_PREV:     'switch-input-source-backward',
}
_CINNAMON_MENU_APPLET_UUID = 'menu@cinnamon.org'


def read_cinnamon() -> dict:
    results_dct = read_gsettings_family(_CINNAMON_WM_SCHEMA, _CINNAMON_WM_SLOT_KEY_DCT)

    overlay_value = read_spices_setting(_CINNAMON_MENU_APPLET_UUID, 'overlay-key')
    if overlay_value:
        for alternate_str in str(overlay_value).split('::'):
            combo_str = normalize_gtk_accel(alternate_str.strip())
            if combo_str is None:
                continue
            results_dct[SLOT_LAUNCHER_UI] = (
                STATUS_RESOLVED, combo_str, str(overlay_value),
                'menu applet overlay-key (first alternate)')
            break
    return results_dct


# COSMIC: shortcuts in cosmic-config layered RON files (no gsettings).
# The sole input-switch action is System(InputSourceSwitch), default
# Super+Space (cosmic-comp data/keybindings.ron line 102, 2026-08); a
# forward cycle, so it maps to the 'next' slot. The launcher is
# System(Launcher), default bare Super (modifier-only binding).
_COSMIC_ACTION_SLOT_DCT = {
    'InputSourceSwitch':    SLOT_INPUT_SWITCH_NEXT,
    'Launcher':             SLOT_LAUNCHER_UI,
}


def read_cosmic() -> dict:
    return read_cosmic_shortcuts(_COSMIC_ACTION_SLOT_DCT)


# MATE (Marco on X11, Polo on Wayland): Alt+Space is the window menu, so
# the launcher stand-in is the Run dialog. Marco and Polo both bind Marco's
# 'panel-run-dialog' key (type 's', default '<Alt>F2', 'disabled' when
# unbound). Without the org.mate.Marco schemas the read finds nothing
# and the static table default applies (Alt-F2). Mint and Ubuntu MATE
# off Polo and Wayfire prefer their menu key (read_mate_distro_menu, below).
_MARCO_GLOBAL_KB_SCHEMA = 'org.mate.Marco.global-keybindings'


def read_mate() -> dict:
    return read_gsettings_family(
        _MARCO_GLOBAL_KB_SCHEMA, {SLOT_LAUNCHER_UI: 'panel-run-dialog'},
        notes_dct={SLOT_LAUNCHER_UI: 'Marco panel-run-dialog (Run dialog)'})


# MATE menu applets by DISTRO_ID (X11 key grabs, so not used under Polo
# or Wayfire):
# mintMenu on Mint and Brisk Menu on Ubuntu MATE. Both keep the hotkey
# in a 'hot-key' key (type 's', default 'Super_L', a GTK accelerator; an
# empty value binds nothing). Only a resolved key counts: unbound, empty,
# unparseable or schema missing leaves the Run dialog key in charge.
_MATE_DISTRO_MENU_DCT = {
    'mint':     ('com.linuxmint.mintmenu',          'mintMenu hot-key'),
    'ubuntu':   ('com.solus-project.brisk-menu',    'Brisk Menu hot-key'),
}


def read_mate_distro_menu(distro_id_str: str) -> dict:
    menu_entry = _MATE_DISTRO_MENU_DCT.get(distro_id_str)
    if menu_entry is None:
        return {}
    schema_str, note_str = menu_entry
    results_dct = read_gsettings_family(
        schema_str, {SLOT_LAUNCHER_UI: 'hot-key'},
        notes_dct={SLOT_LAUNCHER_UI: note_str})
    launcher_result = results_dct.get(SLOT_LAUNCHER_UI)
    if launcher_result is None or launcher_result[0] != STATUS_RESOLVED:
        return {}
    return results_dct


# LXQt on X11: the panel's menu plugin registers its key with the
# lxqt-globalkeysd daemon. Fancy Menu is the default since LXQt 2; an
# entry of the older Main Menu can stay behind in the user's file.
_LXQT_MENU_ACTION_PATHS = (
    '/panel/fancymenu/show_hide',
    '/panel/mainmenu/show_hide',
)


def read_lxqt() -> dict:
    launcher_result = read_lxqt_panel_action(_LXQT_MENU_ACTION_PATHS)
    if launcher_result is None:
        return {}
    return {SLOT_LAUNCHER_UI: launcher_result}


# Cutefish 1.0 and later: the Launchpad's key, from the compositor. The
# installer changes it from a Super tap to Super+Escape; the user can set
# another. Read at each start of the config, which waits for the answer.
_CUTEFISH_ANSWER_LIMIT_SECS = 3
_CUTEFISH_MODIFIERS = (
    (cutefish_shortcuts.SHIFT,      'Shift'),
    (cutefish_shortcuts.CONTROL,    'C'),
    (cutefish_shortcuts.ALT,        'Alt'),
    (cutefish_shortcuts.META,       'Super'),
)


def read_cutefish() -> dict:
    shortcuts = cutefish_shortcuts.read_shortcuts(_CUTEFISH_ANSWER_LIMIT_SECS)
    keys_dct = (shortcuts or {}).get(cutefish_shortcuts.LAUNCHPAD_ACTION)
    if keys_dct is None:
        debug("SPOTL: The key of Cutefish's Launchpad could not be read; using the default.", ctx='DT')
        return {}
    note_str = "Cutefish's Launchpad"
    if not keys_dct:
        error("SPOTL: Cutefish's Launchpad has no key; Cmd+Space has nothing to emit.", ctx='DT')
        return {SLOT_LAUNCHER_UI: (STATUS_DISABLED, None, '', note_str)}
    known_bits = sum(bit for bit, _ in _CUTEFISH_MODIFIERS)
    for (_, modifiers), keysym_name in keys_dct.items():
        key_name = keyname_from_keysym(keysym_name)
        if key_name is None or modifiers & ~known_bits:
            continue
        combo_str = '-'.join([word for bit, word in _CUTEFISH_MODIFIERS if modifiers & bit] + [key_name])
        return {SLOT_LAUNCHER_UI: (STATUS_RESOLVED, combo_str, keysym_name, note_str)}
    return {}


# Window managers whose users write their own bindings: the binding that
# runs a known launcher. Without one the table default is used, unless
# that key was seen doing something else.
_WM_BIND_READERS_DCT = {
    'hyprland': read_hyprland_binds,
    'i3':       read_i3_binds,
    'niri':     read_niri_binds,
    'sway':     read_sway_binds,
}


def _wm_launcher(desktop_env: str) -> dict:
    binds_lst = _WM_BIND_READERS_DCT[desktop_env]()
    if binds_lst is None:
        debug(f"SPOTL: Bindings of '{desktop_env}' could not be read; using the default.", ctx='DT')
        return {}
    bind = pick_launcher_bind(binds_lst)
    if bind is not None:
        return {SLOT_LAUNCHER_UI: (
            STATUS_RESOLVED, bind.combo, bind.argument, f'{desktop_env} binding of a launcher')}
    result = default_taken_result(binds_lst, LAUNCHER_DEFAULTS_DCT.get(desktop_env))
    if result is None:
        return {}
    error(f"SPOTL: No known launcher in the bindings of '{desktop_env}', and the default key "
            'does something else there; Cmd+Space has nothing to emit.', ctx='DT')
    return {SLOT_LAUNCHER_UI: result}


def read_wm_launcher(desktop_env: str) -> dict:
    # Users write these files: no surprise in one may stop the keymapper config.
    try:
        return _wm_launcher(desktop_env)
    except Exception as read_err:
        error(f"SPOTL: Reading the bindings of '{desktop_env}' failed; using the default: "
                f'{read_err!r}', ctx='DT')
        return {}


READERS_DCT = {
    'kde':      read_kde,
    'plasma':   read_kde,
    'gnome':    read_gnome,
    'cinnamon': lambda ver: read_cinnamon(),
    'cosmic':   lambda ver: read_cosmic(),
    'mate':     lambda ver: read_mate(),
    'hyprland': lambda ver: read_wm_launcher('hyprland'),
    'i3':       lambda ver: read_wm_launcher('i3'),
    'niri':     lambda ver: read_wm_launcher('niri'),
    'sway':     lambda ver: read_wm_launcher('sway'),
}

# End of file #
