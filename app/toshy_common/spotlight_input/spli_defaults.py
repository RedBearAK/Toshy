#!/usr/bin/env python3
"""
toshy_common/spotlight_input/spli_defaults.py

Slot model and static default tables for the Spotlight/input-switching
feature: launcher invocation plus keyboard input source switching, with
semantic slot names so diagnostics show what each native action does.

Defaults are seeded from Toshy's long-standing static per-DE remaps in
the default config (battle-tested provenance), pending per-DE source
verification passes.
"""
__version__ = '20261229'


SLOT_LAUNCHER_UI            = 'launcher_ui'
SLOT_INPUT_SWITCH_LAST      = 'input_switch_last'       # last-used toggle (macOS primary)
SLOT_INPUT_SWITCH_NEXT      = 'input_switch_next'       # cycle forward in list
SLOT_INPUT_SWITCH_PREV      = 'input_switch_prev'       # cycle backward in list

SLOT_NAMES = (
    SLOT_LAUNCHER_UI,
    SLOT_INPUT_SWITCH_LAST,
    SLOT_INPUT_SWITCH_NEXT,
    SLOT_INPUT_SWITCH_PREV,
)

# Launcher output combos per DE (from the static config entries).
# 'Super' means a bare Super tap (Key.LEFT_META in the old entries).
LAUNCHER_DEFAULTS_DCT = {
    'kde':          'Alt-Space',        # krunner drop-down
    # GNOME entries are LAST-RESORT only (gsettings unreadable): the
    # live toggle-overview -> overlay-key chain in spli_readers is
    # authoritative, and a readable-but-unbound system resolves DISABLED
    # with a loud journal error instead of falling through to these.
    'gnome':        'Shift-C-Space',    # Toshy-setup toggle-overview binding
    'cinnamon':     'Super',            # menu applet overlay-key default Super_L
    'mate':         'Alt-F2',           # Run dialog (Marco/Polo 'panel-run-dialog' default)
    'cosmic':       'Super',
    'pop':          'Super',
    'dde':          'Super',
    'deepin':       'Super',
    'nebide':       'Super',
    'icewm':        'Super',
    'sway':         'Super-d',
    'lxqt':         'Alt-F1',           # panel menu default (lxqt-panel, 2026-12)
    'hyprland':     'Super-d',
    'i3':           'Super-d',          # dmenu (config wizard's default modifier, 2026-12)
    'miracle-wm':   'Super-d',
    'niri':         'Super-d',          # fuzzel (default-config.kdl, 2026-12)
    'pantheon':     'Alt-F2',
    'qtile':        'Super-r',          # command prompt (default config, 2026-12)
    'enlightenment': 'C-Alt-Space',
}

# GNOME pre-45 launcher differs.
LAUNCHER_GNOME_PRE45 = 'Super-s'

# KDE 4: KRunner's key there; nothing is bound to Alt+Space (kde-workspace 4.11).
LAUNCHER_KDE4 = 'Alt-F2'

# LXQt on Wayland: the compositor owns the shortcuts, and lxqt-wayland-session
# ships a config for most. The ones that open the menu or the runner with a key
# other than Alt+F1, by WINDOW_MGR (2026-12).
LAUNCHER_LXQT_WAYLAND_DCT = {
    'hyprland':     'Super',            # panel menu
    'river':        'Alt-Space',        # lxqt-runner (the menu has no key)
    'sway':         'Alt-Space',        # lxqt-runner (the menu has no key)
    'wayfire':      'Super',            # panel menu
}

# Cutefish 1.0 and later (its own compositor): the Launchpad's key as the Toshy installer sets it.
# Cutefish's own is a Super tap, which the live reader finds where the installer has not changed
# it. Not in the table above, because older versions, which run KWin, have the same desktop name.
LAUNCHER_CUTEFISH_COMPOSITOR = 'Super-Esc'

# Input switching defaults per DE: slot -> combo. KDE matches macOS
# (primary = last-used); GNOME-family offers forward/backward cycling.
INPUT_DEFAULTS_DCT = {
    'cosmic': {
        SLOT_INPUT_SWITCH_NEXT:     'Super-Space',
    },
    'kde': {
        SLOT_INPUT_SWITCH_LAST:     'Alt-Super-L',
        SLOT_INPUT_SWITCH_NEXT:     'Alt-Super-K',
    },
    'gnome': {
        SLOT_INPUT_SWITCH_NEXT:     'Super-Space',
        SLOT_INPUT_SWITCH_PREV:     'Shift-Super-Space',
    },
}

# End of file #
