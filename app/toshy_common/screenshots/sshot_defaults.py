#!/usr/bin/env python3
"""
toshy_common/screenshots/sshot_defaults.py

Slot model, status constants, and static default tables for the screenshot
shortcut detection system.

The "slots" are named after the exact purpose of each macOS screenshot
shortcut. The values in the static tables are pre-normalized xwaykeyz
output combo strings (what Toshy should EMIT on each desktop environment
to trigger the equivalent native action).

Static tables are the fallback tier used when live settings cannot be
read. Every table carries provenance comments naming the upstream source
file and the version/refs it was verified against, so re-verification is
a single grep against a fresh source tarball rather than archaeology.

macOS shortcut reference (verified against Apple support docs, 2026-08):
    Shift+Cmd+3             fullscreen capture, saved to file
    Shift+Cmd+4             area (drag-select) capture, saved to file
    Shift+Cmd+4, Space      window capture, saved to file
    Shift+Cmd+5             interactive screenshot/recording toolbar
    + Control (any above)   destination becomes clipboard instead of file
"""
__version__ = '20261229'



###################################################################################################
###  SLOT MODEL
###################################################################################################

# Slot name constants. Hierarchical naming keeps related slots together
# in autocomplete, and the names describe the exact original macOS purpose.
SLOT_FULLSCREEN_TO_FILE         = 'fullscreen_to_file'
SLOT_FULLSCREEN_TO_CLIPBOARD    = 'fullscreen_to_clipboard'
SLOT_AREA_TO_FILE               = 'area_to_file'
SLOT_AREA_TO_CLIPBOARD          = 'area_to_clipboard'
SLOT_WINDOW_TO_FILE             = 'window_to_file'
SLOT_WINDOW_TO_CLIPBOARD        = 'window_to_clipboard'
SLOT_INTERACTIVE_UI             = 'interactive_ui'

SLOT_NAMES = (
    SLOT_FULLSCREEN_TO_FILE,
    SLOT_FULLSCREEN_TO_CLIPBOARD,
    SLOT_AREA_TO_FILE,
    SLOT_AREA_TO_CLIPBOARD,
    SLOT_WINDOW_TO_FILE,
    SLOT_WINDOW_TO_CLIPBOARD,
    SLOT_INTERACTIVE_UI,
)

# Status and source constants live in toshy_common.shortcut_detect
# (sc_det_result.py); this module holds only the screenshot domain.


###################################################################################################
###  STATIC DEFAULT TABLES (fallback tier when live settings are unreadable)
###################################################################################################

# KDE Plasma / Spectacle
# Source-verified against Spectacle source, KGlobalAccel registration block
# in src/SpectacleCore.cpp and action objectNames in src/ShortcutActions.cpp.
# Identical defaults across v21.12.3, v23.08.5, and master (2026-08):
#   _launch                      = Print              (interactive UI)
#   FullScreenScreenShot         = Shift+Print
#   RectangularRegionScreenShot  = Meta+Shift+Print
#   ActiveWindowScreenShot       = Meta+Print         (immediate, focused win)
#   WindowUnderCursorScreenShot  = Meta+Ctrl+Print    (interactive Select Window)
# Window slots use WindowUnderCursorScreenShot, NOT ActiveWindowScreenShot:
# live testing (2026-08) confirmed ActiveWindow captures the focused window
# immediately, while WindowUnderCursor opens Spectacle's interactive
# "Select Window" picker -- the true twin of macOS's 4-then-Space camera
# mode (any window can be chosen, including background windows).
# Spectacle has no separate clipboard-destination shortcuts; capture
# destination is governed by Spectacle's own settings. Clipboard slots
# therefore mirror the file slots (capture still happens; destination
# follows the user's Spectacle configuration).
KDE_DEFAULTS_DCT = {
    SLOT_INTERACTIVE_UI:            'Print',
    SLOT_FULLSCREEN_TO_FILE:        'Shift-Print',
    SLOT_AREA_TO_FILE:              'Shift-Super-Print',
    SLOT_WINDOW_TO_FILE:            'C-Super-Print',
    SLOT_FULLSCREEN_TO_CLIPBOARD:   'Shift-Print',
    SLOT_AREA_TO_CLIPBOARD:         'Shift-Super-Print',
    SLOT_WINDOW_TO_CLIPBOARD:       'C-Super-Print',
}

# GNOME 42 and later (gnome-shell screenshot UI)
# Source-verified against GNOME/gnome-shell main (2026-08),
# data/org.gnome.shell.gschema.xml.in, schema org.gnome.shell.keybindings:
#   show-screenshot-ui   = ['Print']
#   screenshot           = ['<Shift>Print']
#   screenshot-window    = ['<Alt>Print']
# There is no direct area-capture binding on GNOME 42+; the screenshot UI
# opens in area-selection mode, so the area slots emit the UI binding.
# GNOME 42+ saves to file AND copies to clipboard on every capture, so
# clipboard slots mirror the file slots (behavioral superset upstream).
GNOME_42_DEFAULTS_DCT = {
    SLOT_INTERACTIVE_UI:            'Print',
    SLOT_FULLSCREEN_TO_FILE:        'Shift-Print',
    SLOT_WINDOW_TO_FILE:            'Alt-Print',
    SLOT_AREA_TO_FILE:              'Print',
    SLOT_FULLSCREEN_TO_CLIPBOARD:   'Shift-Print',
    SLOT_WINDOW_TO_CLIPBOARD:       'Alt-Print',
    SLOT_AREA_TO_CLIPBOARD:         'Print',
}

# GNOME 41 and earlier, and Budgie (gnome-settings-daemon media-keys)
# Source-verified against GNOME/gnome-settings-daemon tag 41.0,
# data/org.gnome.settings-daemon.plugins.media-keys.gschema.xml.in:
#   screenshot            = 'Print'
#   window-screenshot     = '<Alt>Print'
#   area-screenshot       = '<Shift>Print'
#   screenshot-clip       = '<Ctrl>Print'
#   window-screenshot-clip = '<Ctrl><Alt>Print'
#   area-screenshot-clip  = '<Ctrl><Shift>Print'
# No interactive UI binding exists in this era.
GNOME_LEGACY_DEFAULTS_DCT = {
    SLOT_FULLSCREEN_TO_FILE:        'Print',
    SLOT_WINDOW_TO_FILE:            'Alt-Print',
    SLOT_AREA_TO_FILE:              'Shift-Print',
    SLOT_FULLSCREEN_TO_CLIPBOARD:   'C-Print',
    SLOT_WINDOW_TO_CLIPBOARD:       'C-Alt-Print',
    SLOT_AREA_TO_CLIPBOARD:         'Shift-C-Print',
}

# Cinnamon
# Source-verified against linuxmint/cinnamon-desktop master (2026-08),
# schemas/org.cinnamon.desktop.keybindings.media-keys.gschema.xml.in.
# Key names and defaults are identical to the GNOME legacy convention
# (with '<Control>' spelling in the schema).
CINNAMON_DEFAULTS_DCT = {
    SLOT_FULLSCREEN_TO_FILE:        'Print',
    SLOT_WINDOW_TO_FILE:            'Alt-Print',
    SLOT_AREA_TO_FILE:              'Shift-Print',
    SLOT_FULLSCREEN_TO_CLIPBOARD:   'C-Print',
    SLOT_WINDOW_TO_CLIPBOARD:       'C-Alt-Print',
    SLOT_AREA_TO_CLIPBOARD:         'Shift-C-Print',
}

# MATE
# Source-verified against mate-desktop/marco master (2026-08),
# src/org.mate.marco.gschema.xml, schema org.mate.Marco.global-keybindings:
#   run-command-screenshot        = 'Print'
#   run-command-window-screenshot = '<Alt>Print'
#   run-command-area-screenshot   = '<Shift>Print'
# Marco uses the special string 'disabled' as its disabled sentinel.
# MATE has no clipboard-destination or interactive UI bindings.
MATE_DEFAULTS_DCT = {
    SLOT_FULLSCREEN_TO_FILE:        'Print',
    SLOT_WINDOW_TO_FILE:            'Alt-Print',
    SLOT_AREA_TO_FILE:              'Shift-Print',
}

# XFCE
# [?] No Print bindings are shipped in xfce4-settings or xfce4-screenshooter
# source (verified 2026-08); the common Print/Alt+Print/Shift+Print trio is
# provided by DISTRO default-settings packages and varies. The live reader
# (user + /etc/xdg xfconf XML) is the reliable path for XFCE; this table is
# a soft guess matching the most widely shipped distro defaults.
XFCE_DEFAULTS_DCT = {
    SLOT_FULLSCREEN_TO_FILE:        'Print',
    SLOT_WINDOW_TO_FILE:            'Alt-Print',
    SLOT_AREA_TO_FILE:              'Shift-Print',
}

# Deepin / DDE
# Source-verified against linuxdeepin's gsettings schema
# com.deepin.dde.keybinding.system and the shortcut configs that replace it
# (org.deepin.dde.keybinding.shortcut.app.*), 2026-12; the keys are the same:
#   screenshot-fullscreen = ['Print']
#   screenshot-window     = ['<Alt>Print']
#   screenshot            = ['<Control><Alt>A']   (area selection + toolbar)
#   screenshot-delayed    = ['<Control>Print']    (captures after 5 s)
# There are no clipboard bindings. The tool (deepin-screen-recorder) copies
# every capture to the clipboard besides saving it, so clipboard slots
# mirror the file slots; the generic Ctrl+Print would be the delayed shot.
DEEPIN_DEFAULTS_DCT = {
    SLOT_INTERACTIVE_UI:            'C-Alt-A',
    SLOT_FULLSCREEN_TO_FILE:        'Print',
    SLOT_WINDOW_TO_FILE:            'Alt-Print',
    SLOT_AREA_TO_FILE:              'C-Alt-A',
    SLOT_FULLSCREEN_TO_CLIPBOARD:   'Print',
    SLOT_WINDOW_TO_CLIPBOARD:       'Alt-Print',
    SLOT_AREA_TO_CLIPBOARD:         'C-Alt-A',
}

# niri
# Source-verified against niri main and its latest tag (2026-12),
# resources/default-config.kdl; every installed config starts as a copy:
#   Print       { screenshot; }           (interactive UI, area selection)
#   Ctrl+Print  { screenshot-screen; }
#   Alt+Print   { screenshot-window; }
# Every capture goes to a file and the clipboard, so clipboard slots
# mirror the file slots.
NIRI_DEFAULTS_DCT = {
    SLOT_INTERACTIVE_UI:            'Print',
    SLOT_FULLSCREEN_TO_FILE:        'C-Print',
    SLOT_WINDOW_TO_FILE:            'Alt-Print',
    SLOT_AREA_TO_FILE:              'Print',
    SLOT_FULLSCREEN_TO_CLIPBOARD:   'C-Print',
    SLOT_WINDOW_TO_CLIPBOARD:       'Alt-Print',
    SLOT_AREA_TO_CLIPBOARD:         'Print',
}

# Command fallbacks: per-DE, per-slot candidate command lines used by the
# keymap builder ONLY for slots that resolve as unresolved (no native
# binding exists to emit). Candidates are tried in order at keystroke
# time via launch_detached(), which returns False when the executable is
# not on PATH -- so no DE version detection is needed: whichever tool the
# installed DE actually ships is the one that runs.
#
# Cinnamon: no interactive-UI action exists in the media-keys schema at
# all (the six capture keys are the entire schema), so the interactive
# slot can never resolve natively. csd-media-keys on linuxmint master
# (2026-08) executes 'cinnamon-screenshot' (flag set verified in its
# application.py argparse, incl. -i/--interactive), but Mint 22.3 still
# ships gnome-screenshot (live-verified 2026-08), which takes the same
# -i flag. The candidate chain makes the transition timing irrelevant:
# whichever tool is on PATH is the one that runs.
# Command OVERRIDES: per-DE, per-slot candidates that take precedence
# over emitting the slot's native combo, for slots where the native
# action is semantically inferior to running the tool with arguments
# (native shortcut paths are argument-blind: csd-media-keys hardcodes
# its invocations). Same candidate-chain mechanics as the fallbacks.
#
# Cinnamon window capture: the native window-screenshot action captures
# the focused window instantly (no picker, no delay control; live-tested
# Mint 22.3, 2026-08). cinnamon-screenshot's --select-window flag is a
# true interactive window picker (verified in screenshot_backend.py,
# linuxmint master 2026-08) -- the faithful macOS camera-mode twin.
# gnome-screenshot (current Mint) approximates with the interactive
# dialog preseeded to Window mode + delay: press the button, then focus
# the target window before the delay expires.
CMD_OVERRIDES_DCT = {
    'cinnamon': {
        SLOT_WINDOW_TO_FILE: [
            ['cinnamon-screenshot', '--select-window'],
            ['gnome-screenshot', '--window', '--interactive', '--delay', '5'],
        ],
        SLOT_WINDOW_TO_CLIPBOARD: [
            ['cinnamon-screenshot', '--select-window', '--clipboard'],
            ['gnome-screenshot', '--window', '--interactive', '--delay', '5'],
        ],
    },
}

# COSMIC: the compositor binds exactly one screenshot action -- bare
# Print -> System(Screenshot) (cosmic-comp data/keybindings.ron:114,
# 2026-08), which the settings daemon maps to running 'cosmic-screenshot'
# (cosmic-settings-daemon data/system_actions.ron). The tool has NO
# per-mode flags (only --interactive/--modal/--notify/--save-dir,
# verified in its main.rs clap args): output/window/rectangle selection
# happens INSIDE the portal overlay UI. So per-mode native emission is
# impossible; capture slots run the overlay via command fallbacks, and
# only the interactive slot has a native shortcut to detect.
COSMIC_DEFAULTS_DCT = {
    SLOT_INTERACTIVE_UI:            'Print',
}

# LXQt: lxqt-globalkeys ships one screenshot shortcut, Print, which runs
# ScreenGrab; the configs of lxqt-wayland-session bind Print too. An area
# has no key of its own, so it runs 'screengrab -r' (--region, ScreenGrab
# src/core/core.cpp, 2026-12). The user picks file or clipboard in
# ScreenGrab's window, so clipboard slots mirror the file slots.
LXQT_DEFAULTS_DCT = {
    SLOT_FULLSCREEN_TO_FILE:        'Print',
    SLOT_FULLSCREEN_TO_CLIPBOARD:   'Print',
}

# Cutefish 1.0 and later (its own compositor), in the keyboard mode 'pc' that
# the Toshy installer sets (cutefish-compositor
# src/accelerators/accelerator_table.h, 2026-12): start-capture-mode, the
# tool; take-screenshot; take-partial-screenshot. The actions that go to the
# clipboard have no key in that mode, so their slots mirror the file slots.
# There is none for a window. Not in a table by desktop name: older versions,
# which run KWin, have the same one.
CUTEFISH_COMPOSITOR_DEFAULTS_DCT = {
    SLOT_INTERACTIVE_UI:            'Print',
    SLOT_FULLSCREEN_TO_FILE:        'Shift-Print',
    SLOT_AREA_TO_FILE:              'Shift-Super-Print',
    SLOT_FULLSCREEN_TO_CLIPBOARD:   'Shift-Print',
    SLOT_AREA_TO_CLIPBOARD:         'Shift-Super-Print',
}

CMD_FALLBACKS_DCT = {
    'lxqt': {
        SLOT_AREA_TO_FILE:              [['screengrab', '-r']],
        SLOT_AREA_TO_CLIPBOARD:         [['screengrab', '-r']],
    },
    'cosmic': {
        SLOT_FULLSCREEN_TO_FILE:        [['cosmic-screenshot']],
        SLOT_FULLSCREEN_TO_CLIPBOARD:   [['cosmic-screenshot']],
        SLOT_AREA_TO_FILE:              [['cosmic-screenshot']],
        SLOT_AREA_TO_CLIPBOARD:         [['cosmic-screenshot']],
        SLOT_WINDOW_TO_FILE:            [['cosmic-screenshot']],
        SLOT_WINDOW_TO_CLIPBOARD:       [['cosmic-screenshot']],
    },
    'cinnamon': {
        SLOT_INTERACTIVE_UI: [
            ['cinnamon-screenshot', '-i'],
            ['gnome-screenshot', '-i'],
        ],
    },
}

# Unknown desktop environments: the gnome-settings-daemon heritage
# convention is the closest thing Linux has to a lingua franca for
# screenshot shortcuts, so it serves as the highest-probability guess.
GENERIC_DEFAULTS_DCT = {
    SLOT_FULLSCREEN_TO_FILE:        'Print',
    SLOT_WINDOW_TO_FILE:            'Alt-Print',
    SLOT_AREA_TO_FILE:              'Shift-Print',
    SLOT_FULLSCREEN_TO_CLIPBOARD:   'C-Print',
    SLOT_WINDOW_TO_CLIPBOARD:       'C-Alt-Print',
    SLOT_AREA_TO_CLIPBOARD:         'Shift-C-Print',
}

# End of file #
