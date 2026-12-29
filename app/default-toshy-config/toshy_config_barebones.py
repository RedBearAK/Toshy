# -*- coding: utf-8 -*-
__version__ = '20261228'
###############################################################################
############################   Welcome to Toshy!   ############################
###
###  This is a highly customized fork of the config file that powers
###  Kinto.sh, by Ben Reaves
###      (https://kinto.sh)
###
###  All credit for the basis of this config goes to Ben Reaves.
###      (https://github.com/rbreaves/kinto/)
###
###  Much assistance was provided by Josh Goebel, the developer of the
###  `xkeysnail` fork `keyszer`, which is now forked into `xwaykeyz` to
###  provide support for some (most?) Wayland environments.
###      (http://github.com/joshgoebel/keyszer)
###
###############################################################################

import os
import re
import sys
import time
import shutil
import inspect
import textwrap
import subprocess

# Removing problematic types before they get deprecated:
# from typing import Any, Callable, Optional, Union, List, Dict, Tuple
from subprocess import DEVNULL

from xwaykeyz.config_api import *
from xwaykeyz import config_api as xwaykeyz_config_api
from xwaykeyz.lib.key_context import KeyContext
from xwaykeyz.lib.logger import debug, error
from xwaykeyz.models.modifier import Modifier


###################################################################################################
###  SLICE_MARK_START: keymapper_api  ###  EDITS OUTSIDE THESE MARKS WILL BE LOST ON UPGRADE

# Keymapper-specific config settings - REMOVE OR SET TO DEFAULTS FOR DISTRIBUTION
dump_diagnostics_key(Key.F15)   # default key: F15
emergency_eject_key(Key.F16)    # default key: F16

timeouts(
    multipurpose        = 1,        # default: 1 sec
    suspend             = 0,        # default: 0 sec
    # A `name=` argument exists (default "global") but is intentionally not
    # passed here, so this config still loads on older keymapper versions
    # whose timeouts() signature predates conditional timeout support.
)

# Delays often needed for Wayland and/or virtual machines or slow systems
throttle_delays(
    key_pre_delay_ms    = 8,      # default: 0 ms, range: 0-150 ms, suggested: 1-50 ms
    key_post_delay_ms   = 12,      # default: 0 ms, range: 0-150 ms, suggested: 1-100 ms
)


# ─── Devices API Reference ───────────────────────────────────────────────────
#
# Use `devices_api()` to control which input devices the keymapper grabs.
# Run `toshy-devices` to see all available identifiers for connected devices.
#
# Both `only_devices` and `ignore_devices` accept lists of strings.
# Each string can be any of the following match types:
#
#   'AT Translated Set 2 keyboard'                          # device name
#   '/dev/input/event3'                                     # device path (volatile across reboots)
#   '/dev/input/by-id/usb-Example_Keyboard-event-kbd'       # by-id symlink (stable, USB/BT only)
#   'b0003:v1234:p5678:e0001:nab12cd34'                     # synthetic ID (stable, any device)
#   'b0003:v1234:p5678:e0001:nab12cd34@usb-0000:00:14.0'    # synthetic ID with bus path (stable)
#   'AA:BB:CC:DD:EE:FF'                                     # device uniq (stable, rarely populated)
#
# NOTE: Device paths like /dev/input/eventN can change across reboots or
# when devices are unplugged and reconnected. Prefer device name, by-id
# path, or synthetic ID for entries that should survive across reboots.

devices_api(

    # Only the specified devices will be "grabbed" and watched for
    # during device connections/disconnections. When empty or omitted,
    # the keymapper autodetects all keyboard-like devices.
    only_devices = [
        # 'Example Keyboard Name',
    ],

    # Devices to never grab, even if they match autodetection or the
    # allowlist above. Useful for combo keyboard/mouse devices that
    # cause pointer stutter when grabbed, or media control devices
    # that do not need remapping.
    ignore_devices = [
        # 'Example Wireless Receiver Mouse',
    ],
)


# Requires xwaykeyz v1.23.0 or later
try:
    keyboard_layout_correction(
        correction_enabled  = False,
        correct_number_row  = False,
        symbol_miss_policy  = 'fold',
        folded_miss_policy  = 'placeholder',
        symbol_placeholder  = '?'
    )
except NameError:
    pass


###########################################################
# Use this ONLY if you want near zero CPU usage for held,
# repeating keys. This will bypass the new repeating keys
# cache mechanism that reduces CPU usage for repeats to
# very low levels (but not zero), in xwaykeyz>=1.11.0.
#
# This override will BREAK shortcuts like Emacs-style
# cursor movement, which will not be able to repeat.
#
# A warning will appear in verbose debug logging.
###########################################################
# ignore_repeating_keys(True)


###  SLICE_MARK_END: keymapper_api  ###  EDITS OUTSIDE THESE MARKS WILL BE LOST ON UPGRADE
###################################################################################################



###################################################################################################
# Some important setup work necessary to make custom preferences,
# notifications and Synergy log monitoring work.
home_dir = os.path.expanduser('~')
icons_dir = os.path.join(home_dir, '.local', 'share', 'icons')

# get the path of this file (not the main module loading it)
config_globals = inspect.stack()[1][0].f_globals
current_folder_path = os.path.dirname(os.path.abspath(config_globals["__config__"]))
# Toshy's own modules are in 'app' beside this file, and are looked at first. A module of your own can
# be beside this file too, and an update leaves it there.
sys.path.insert(0, current_folder_path)
sys.path.insert(0, os.path.join(current_folder_path, 'app'))

from toshy_common.stdio_fence import harden_stdio
harden_stdio()      # first, before any output: no message can raise UnicodeEncodeError

# Local imports after path has been set
from toshy_common.builtin_input_devices import builtin_devices_to_ignore, merged_device_list
from toshy_common                       import dialog_helper
from toshy_common.env_context           import detect_environment, unidentified_env_parts
from toshy_common.kblayout_setup        import current_layout_name, start_kblayout_correction
from toshy_common.machine_context       import get_machine_id_hash
from toshy_common.notification_manager  import NotificationManager
from toshy_common.overlay_context       import OverlayFlag as OFlag
from toshy_common.proc_launcher         import launch_detached
from toshy_common.runtime_utils         import sanitize_text
from toshy_common.settings_class        import Settings
from toshy_common.terminal_utils        import render_pango_text
from toshy_common.toshy_folders         import program_folder

# Start up the mechanism that optionally auto-corrects keycodes that
# differ from the standard US-default key definitions in kernel/keymapper.
start_kblayout_correction()

assets_path         = os.path.join(program_folder(current_folder_path), 'assets')
icon_file_active    = os.path.join(assets_path, "toshy_app_icon_rainbow.svg")
icon_file_grayscale = os.path.join(assets_path, "toshy_tray_undefined_color.svg")
icon_file_inverse   = os.path.join(assets_path, "toshy_tray_inactive_color.svg")

# Toshy config file
TOSHY_PART      = 'config-barebones'   # CUSTOMIZE TO SPECIFIC TOSHY COMPONENT! (gui, tray, config)
TOSHY_PART_NAME = 'Toshy Barebones Config'
APP_VERSION     = __version__

# Settings object used to tweak preferences "live" between gui, tray and config.
cnfg = Settings(current_folder_path)
cnfg.watch_database()           # activate watchdog observer on the sqlite3 db file
cnfg.watch_shared_devices()     # Look for network KVM apps and watch logs (on server only)
# debug("")
debug(cnfg, ctx="CG")


###################################################################################################
# BUILT-IN HANDHELD DEVICES: the built-in controls of handheld PCs (the controller's emulated
# keyboard, a Steam Deck's power and volume keys) are never grabbed; Toshy is for external
# keyboards there. The table is in 'toshy_common/builtin_input_devices.py'.
# This runs after the 'keymapper_api' slice, so it also reaches a config whose slice was carried
# over from an older version. It keeps the user's own 'only_devices' and 'ignore_devices'
# entries from the devices_api() call in that slice and adds the built-in names to the ignore
# list. A built-in name the user put in 'only_devices' themselves (by exact name) is not
# added: the user's choice wins. The ignore list wins over 'only_devices' in the keymapper.
# This reads '_DEVICE_ARGS', a private name of the keymapper; a public getter there would
# replace it. If it cannot be read, the settings are left alone and an error says so.
# A devices_api() call in a later part of the config replaces these settings, the built-in
# entries included. A '--devices' argument on the keymapper's command line is not seen here,
# so a built-in device named only there stays ignored.
_builtin_ignore_names = builtin_devices_to_ignore()
if _builtin_ignore_names:
    _user_device_args = getattr(xwaykeyz_config_api, '_DEVICE_ARGS', None)
    _user_only_devices = None
    _merged_ignores = None
    if isinstance(_user_device_args, dict):
        _user_only_devices = _user_device_args.get('only_devices', [])
        _merged_ignores = merged_device_list(_user_device_args.get('ignore_devices', []),
                                             _builtin_ignore_names, _user_only_devices)
    if _merged_ignores is not None and isinstance(_user_only_devices, list):
        for _builtin_name in _builtin_ignore_names:
            if _builtin_name in _merged_ignores:
                debug(f"Built-in handheld device will not be grabbed: '{_builtin_name}'",
                        ctx="CG")
            else:
                debug(f"Built-in handheld device kept, because it is listed in only_devices: "
                        f"'{_builtin_name}'", ctx="CG")
        devices_api(only_devices = _user_only_devices, ignore_devices = _merged_ignores)
    else:
        error(f"Could not read the devices_api() settings. Built-in handheld devices may be "
                f"grabbed: {', '.join(repr(name) for name in _builtin_ignore_names)}", ctx="CG")
# END OF BUILT-IN HANDHELD DEVICES



#############################  ENVIRONMENT  ##############################
###                                                                    ###
###                                                                    ###
###      ███████ ███    ██ ██    ██ ██ ██████   ██████  ███    ██      ###
###      ██      ████   ██ ██    ██ ██ ██   ██ ██    ██ ████   ██      ###
###      █████   ██ ██  ██ ██    ██ ██ ██████  ██    ██ ██ ██  ██      ###
###      ██      ██  ██ ██  ██  ██  ██ ██   ██ ██    ██ ██  ██ ██      ###
###      ███████ ██   ████   ████   ██ ██   ██  ██████  ██   ████      ###
###                                                                    ###
###                                                                    ###
##########################################################################
# Set up some useful environment variables

###################################################################################################
###  SLICE_MARK_START: env_overrides  ###  EDITS OUTSIDE THESE MARKS WILL BE LOST ON UPGRADE

# MANUALLY set any environment information if the auto-identification isn't working:
OVERRIDE_DISTRO_ID              = None
OVERRIDE_DISTRO_VER             = None
OVERRIDE_VARIANT_ID             = None
OVERRIDE_SESSION_TYPE           = None
OVERRIDE_DESKTOP_ENV            = None
OVERRIDE_DE_MAJ_VER             = None
OVERRIDE_WINDOW_MGR             = None

wlroots_compositors             = [
    # Comma-separated list of Wayland desktop environments or window managers
    # that should try to use the 'wlroots' window context provider. Use the
    # 'WINDOW_MGR' name that appears when running `toshy-env`, or 'DESKTOP_ENV'
    # if the window manager name is not identified.
    # 'obscurewm',
    # 'unknown-wm',

]

###  SLICE_MARK_END: env_overrides  ###  EDITS OUTSIDE THESE MARKS WILL BE LOST ON UPGRADE
###################################################################################################

# Leave all of this alone! Don't try to override values here.
DISTRO_ID                       = None
DISTRO_VER                      = None
VARIANT_ID                      = None
SESSION_TYPE                    = None
DESKTOP_ENV                     = None
DE_MAJ_VER                      = None
WINDOW_MGR                      = None

env_ctx         = detect_environment()

DISTRO_ID       = locals().get('OVERRIDE_DISTRO_ID')    or env_ctx.DISTRO_ID
DISTRO_VER      = locals().get('OVERRIDE_DISTRO_VER')   or env_ctx.DISTRO_VER
VARIANT_ID      = locals().get('OVERRIDE_VARIANT_ID')   or env_ctx.VARIANT_ID
SESSION_TYPE    = locals().get('OVERRIDE_SESSION_TYPE') or env_ctx.SESSION_TYPE
DESKTOP_ENV     = locals().get('OVERRIDE_DESKTOP_ENV')  or env_ctx.DESKTOP_ENV
DE_MAJ_VER      = locals().get('OVERRIDE_DE_MAJ_VER')   or env_ctx.DE_MAJ_VER
WINDOW_MGR      = locals().get('OVERRIDE_WINDOW_MGR')   or env_ctx.WINDOW_MGR

# debug("")
debug(  f'Toshy (barebones) config sees this environment:'
        f'\n\t{DISTRO_ID        = }'
        f'\n\t{DISTRO_VER       = }'
        f'\n\t{VARIANT_ID       = }'
        f'\n\t{SESSION_TYPE     = }'
        f'\n\t{WINDOW_MGR       = }'
        f'\n\t{DESKTOP_ENV      = }'
        f'\n\t{DE_MAJ_VER       = }', ctx="CG")


# NOTE: List kind of stabilized, so moved all into keymapper wlroots window context method
# during the transition from using "desktop environment" to using "window manager".
known_wlroots_compositors = [
    # 'hyprland',
    # 'labwc',
    # 'miracle-wm',
    # 'miriway',
    # 'miriway-shell',    # actual process name for 'miriway' compositor?
    # 'niri',
    # 'qtile',
    # 'river',
    # 'sway',
    # 'wayfire',
]

# Make sure the 'wlroots_compositors' list variable exists before checking it.
# Older config files won't have it in the 'env_overrides' slice.
wlroots_compositors = locals().get('wlroots_compositors', [])

all_wlroots_compositors = known_wlroots_compositors + wlroots_compositors

# The user's list is matched without regard to case: detection delivers lower-cased
# names, but an entry may have been copied with capitals. Entries that are not
# strings are ignored.
wlroots_compositors_lowered = [
    name.lower() for name in wlroots_compositors if isinstance(name, str)
]

# Direct the keymapper to try to use `wlroots` window context for
# all DEs/WMs in user list, if list is not empty.
# True only where the detected window manager itself goes to the keymapper (the last branch).
_wm_passed_through = False

if wlroots_compositors_lowered and str(WINDOW_MGR).lower() in wlroots_compositors_lowered:
    debug(f"Will use 'wlroots' context provider for '{WINDOW_MGR}' WM", ctx="CG")
    debug("File an issue on GitHub repo if this works for your WM.", ctx="CG")
    _wl_compositor = 'wlroots'
elif wlroots_compositors_lowered and str(DESKTOP_ENV).lower() in wlroots_compositors_lowered:
    debug(f"Will use 'wlroots' context provider for '{DESKTOP_ENV}' DE", ctx="CG")
    debug("File an issue on GitHub repo if this works for your DE.", ctx="CG")
    _wl_compositor = 'wlroots'
elif WINDOW_MGR in known_wlroots_compositors:
    debug(f"WM '{WINDOW_MGR}' is in known 'wlroots' compositor list.", ctx="CG")
    _wl_compositor = 'wlroots'
elif DESKTOP_ENV in known_wlroots_compositors:
    debug(f"DE '{DESKTOP_ENV}' is in known 'wlroots' compositor list.", ctx="CG")
    _wl_compositor = 'wlroots'
# elif (SESSION_TYPE, DESKTOP_ENV) == ('wayland', 'lxqt') and WINDOW_MGR == 'kwin_wayland':
#     # The Toshy KWin script must be installed in the LXQt/KWin environment for this to work!
#     debug(f"DE is LXQt, WM is '{WINDOW_MGR}', using 'kwin_wayland' window context method.", ctx="CG")
#     _desktop_env = 'kde'
# elif (SESSION_TYPE, DESKTOP_ENV) == ('wayland', 'lxqt') and WINDOW_MGR in all_wlroots_compositors:
#     debug(f"DE is LXQt, WM is '{WINDOW_MGR}', using 'wlroots' window context method.", ctx="CG")
#     _desktop_env = 'wlroots'
else:
    _wl_compositor = WINDOW_MGR
    _wm_passed_through = True

# A gamescope session ("Game Mode" on SteamOS and other handheld systems) is not a session
# Toshy remaps in: the keymapper would grab the keyboards that the game and Steam read, with
# no window context to go by. Exit with the keymapper's unsupported-environment status (78),
# which it passes on and the config service unit does not restart on. The units' start
# condition ('tshysvc-session-check') skips the service first; this catches a config started
# another way. Toshy starts again at the next login to a desktop session.
from toshy_common.env_context           import is_gamescope_env, GAMESCOPE_REFUSAL_STATUS
if is_gamescope_env(DESKTOP_ENV, WINDOW_MGR):
    error(f"This is a gamescope session ('Game Mode'), where Toshy does not remap keys. "
            f"Detected: SESSION_TYPE = '{SESSION_TYPE}', DESKTOP_ENV = '{DESKTOP_ENV}', "
            f"WINDOW_MGR = '{WINDOW_MGR}'. Exiting with status {GAMESCOPE_REFUSAL_STATUS}; "
            f"Toshy starts again at the next login to a desktop session.", ctx="CG")
    sys.exit(GAMESCOPE_REFUSAL_STATUS)

# A session type or window manager that detection could not identify (yet, early in a login)
# is no verdict on the session. Exit with status 1, which the config service restarts on,
# instead of letting the keymapper call the session unsupported (status 78, which ends the
# restarts). An x11 session, in any capitals, needs neither and is never stopped here.
_unidentified_parts = unidentified_env_parts(SESSION_TYPE, WINDOW_MGR,
                                             check_window_mgr=_wm_passed_through)
if _unidentified_parts:
    _wlroots_hint = (" If this keeps coming back and the compositor has the wlroots "
                        "foreign-toplevel protocol, set OVERRIDE_WINDOW_MGR = 'wlroots' in the "
                        "'env_overrides' slice of the config, or add the DESKTOP_ENV name to "
                        "'wlroots_compositors' there."
                        if 'window manager' in _unidentified_parts else "")
    error(f"The {' and '.join(_unidentified_parts)} of this session could not be identified "
            f"(yet). Detected: SESSION_TYPE = '{SESSION_TYPE}', WINDOW_MGR = '{WINDOW_MGR}', "
            f"DESKTOP_ENV = '{DESKTOP_ENV}'. Exiting with status 1, so that the config service "
            f"tries again.{_wlroots_hint}", ctx="CG")
    sys.exit(1)

try:
    # Help the keymapper select the correct window context provider object
    environ_api(session_type = SESSION_TYPE, wl_compositor = _wl_compositor) # type: ignore
except NameError:
    error(f"The API function 'environ_api' is not defined yet. Wrong keymapper branch?")
    pass


# Global variable to store the local machine ID at runtime, for machine-specific keymaps.
# Allows syncing a single config file between different machines without overlapping the
# hardware/media key overrides, or any other machine-specific customization.
# Get the ID for each machine with the `toshy-machine-id` command, for use in `if` conditions.
MACHINE_ID = get_machine_id_hash()



#################  VARIABLES  ####################
###                                            ###
###                                            ###
###      ██    ██  █████  ██████  ███████      ###
###      ██    ██ ██   ██ ██   ██ ██           ###
###      ██    ██ ███████ ██████  ███████      ###
###       ██  ██  ██   ██ ██   ██      ██      ###
###        ████   ██   ██ ██   ██ ███████      ###
###                                            ###
###                                            ###
##################################################
# Establish important global variables here


# Variable to hold the keyboard type
KBTYPE = None

# Short names for the `xwaykeyz/keyszer` string and Unicode processing helper functions
ST      = str_to_keystrokes              # 'to_US_keystrokes' is deprecated
UC      = unicode_addr_to_keystrokes     # 'unicode_keystrokes' is deprecated
UCS     = unicode_str_to_keystrokes
ignore_combo = ComboHint.IGNORE

###############################################################################
# This is a "trick" to negate the need to put quotes around all the key labels
# inside the "lists of dicts" to be given to the matchProps() function.
# Makes the variables evaluate to equivalent strings inside the dicts.
# Provides for nice syntax highlighting and visual separation of key:value.
clas        = 'clas'        # key label for matchProps() arg to match: wm_class
name        = 'name'        # key label for matchProps() arg to match: wm_name
devn        = 'devn'        # key label for matchProps() arg to match: device_name
not_clas    = 'not_clas'    # key label for matchProps() arg to NEGATIVE match: wm_class
not_name    = 'not_name'    # key label for matchProps() arg to NEGATIVE match: wm_name
not_devn    = 'not_devn'    # key label for matchProps() arg to NEGATIVE match: device_name
numlk       = 'numlk'       # key label for matchProps() arg to match: numlock_on
capslk      = 'capslk'      # key label for matchProps() arg to match: capslock_on
cse         = 'cse'         # key label for matchProps() arg to enable: case sensitivity
lst         = 'lst'         # key label for matchProps() arg to pass in a [list] of {dicts}
dbg         = 'dbg'         # key label for matchProps() arg to set debugging info string

# global variables for the isDoubleTap() function
tapTime1 = time.time()
tapInterval = 0.24
tapCount = 0
last_dt_combo = None




######################  LISTS  #######################
###                                                ###
###                                                ###
###      ██      ██ ███████ ████████ ███████       ###
###      ██      ██ ██         ██    ██            ###
###      ██      ██ ███████    ██    ███████       ###
###      ██      ██      ██    ██         ██       ###
###      ███████ ██ ███████    ██    ███████       ###
###                                                ###
###                                                ###
######################################################


def toRgxStr(lst_of_str) -> str:
    """
    Convert a list of strings into single casefolded regex pattern string.
    """
    def raise_TypeError(): raise TypeError(f"\n\n###  toRgxStr wants a list of strings  ###\n")
    if not isinstance(lst_of_str, list): raise_TypeError()
    if any([not isinstance(x, str) for x in lst_of_str]): raise_TypeError()
    lst_of_str_clean = [str(x).replace('^','').replace('$','') for x in lst_of_str]
    return "|".join('^'+x.casefold()+'$' for x in lst_of_str_clean)


def negRgx(rgx_str):
    """
    Convert positive match regex pattern into negative lookahead regex pattern.
    """
    # remove any ^$
    rgx_str_strip = str(rgx_str).replace('^','').replace('$','')
    # add back ^$, but only around ENTIRE STRING (ignore any vertical bars/pipes)
    rgx_str_add = str('^'+rgx_str_strip+'$')
    # convert ^$ to complicated negative lookahead pattern that actually works
    neg_rgx_str = str(rgx_str_add).replace('^','^(?:(?!^').replace('$','$).)*$')
    return neg_rgx_str



###################################################################################################
###  SLICE_MARK_START: kbtype_override  ###  EDITS OUTSIDE THESE MARKS WILL BE LOST ON UPGRADE

keyboards_UserCustom_dct = {
    # Add your keyboard device here if its type is misidentified.
    # Valid types to map device to: Apple, Windows, IBM, Chromebook (case sensitive)
    # Example:
    'My Keyboard Device Name': 'Apple',
}

###  SLICE_MARK_END: kbtype_override  ###  EDITS OUTSIDE THESE MARKS WILL BE LOST ON UPGRADE
###################################################################################################

# Create a "UserCustom" keyboard dictionary with casefolded keys
kbds_UserCustom_dct_cf = {k.casefold(): v for k, v in keyboards_UserCustom_dct.items()}


# Lists of keyboard device names, to match keyboard type
keyboards_IBM = [
    # Add specific IBM-style keyboard device names to this list
    'IBM Enhanced (101/102-key) Keyboard',
    'IBM Rapid Access Keyboard',
    'IBM Space Saver II',
    'IBM Model M',
    'IBM Model F',
]
keyboards_Chromebook = [
    # Add specific Chromebook keyboard device names to this list
    'Google.*Keyboard',
]
keyboards_Windows = [
    # Add specific Windows/PC keyboard device names to this list
    'AT Translated Set 2 keyboard',
]
keyboards_Apple = [
    # Add specific Apple/Mac keyboard device names to this list
    'HP TouchPad Wireless Keyboard',    # Missing some keys, but Apple type probably best default
    'Magic Keyboard with Numeric Keypad',
    'Magic Keyboard',
    'Mitsumi Electric Apple Extended USB Keyboard',
    'MX Keys Mac Keyboard',
    'Logitech K811 Keyboard',
    'Griffin Technology, Inc. iMate, USB To ADB Adaptor',
    '.*USB to ADB Adapt.*'  # ADB device is pretty much guaranteed to be an Apple (or NeXT) keyboard
]

kbtype_lists = {
    'IBM':          keyboards_IBM,
    'Chromebook':   keyboards_Chromebook,
    'Windows':      keyboards_Windows,
    'Apple':        keyboards_Apple
}

# List of all known keyboard devices from all lists
all_keyboards       = [kb for kbtype in kbtype_lists.values() for kb in kbtype]

# keyboard lists compiled to regex objects (replacing spaces with wildcards)
kbds_IBM_rgx        = [re.compile(kb.replace(" ", ".*"), re.I) for kb in keyboards_IBM]
kbds_Chromebook_rgx = [re.compile(kb.replace(" ", ".*"), re.I) for kb in keyboards_Chromebook]
kbds_Windows_rgx    = [re.compile(kb.replace(" ", ".*"), re.I) for kb in keyboards_Windows]
kbds_Apple_rgx      = [re.compile(kb.replace(" ", ".*"), re.I) for kb in keyboards_Apple]

# Dict mapping keyboard type keywords onto
kbtype_lists_rgx    = {
    'IBM':          kbds_IBM_rgx,
    'Chromebook':   kbds_Chromebook_rgx,
    'Windows':      kbds_Windows_rgx,
    'Apple':        kbds_Apple_rgx
}

# List of all known keyboard devices from all lists
all_kbds_rgx        = re.compile(toRgxStr(all_keyboards), re.I)

not_win_type_rgx    = re.compile("IBM|Chromebook|Apple", re.I)


# Suggested location for customizing lists and variables for use with the "when" conditions.
###################################################################################################
###  SLICE_MARK_START: user_custom_lists  ###  EDITS OUTSIDE THESE MARKS WILL BE LOST ON UPGRADE



###  SLICE_MARK_END: user_custom_lists  ###  EDITS OUTSIDE THESE MARKS WILL BE LOST ON UPGRADE
###################################################################################################



###################################  CUSTOM FUNCTIONS  ####################################
###                                                                                     ###
###                                                                                     ###
###      ███████ ██    ██ ███    ██  ██████ ████████ ██  ██████  ███    ██ ███████      ###
###      ██      ██    ██ ████   ██ ██         ██    ██ ██    ██ ████   ██ ██           ###
###      █████   ██    ██ ██ ██  ██ ██         ██    ██ ██    ██ ██ ██  ██ ███████      ###
###      ██      ██    ██ ██  ██ ██ ██         ██    ██ ██    ██ ██  ██ ██      ██      ###
###      ██       ██████  ██   ████  ██████    ██    ██  ██████  ██   ████ ███████      ###
###                                                                                     ###
###                                                                                     ###
###########################################################################################


# Instantiate a useful notification object class instance, to make notifications easier
ntfy = NotificationManager(icon_file_active, title='Toshy Alert (Config)')


_broken_cond_notify_cnt = 0
_broken_cond_notify_max = 2

# Kinds the keymapper's guard also reports that are not config errors (nothing is disabled)
_guard_log_only_kinds = ('event dispatch', 'window context')


def _on_broken_conditional(kind, name, exc):
    """Surface a broken `when` conditional on the desktop, at most twice."""
    global _broken_cond_notify_cnt
    if kind in _guard_log_only_kinds:
        error(f"Keymapper reported '{kind}' failure '{name}' (traceback above). "
                f"Not a config error, nothing in the config is disabled.", ctx="CG")
        return
    _broken_cond_notify_cnt += 1
    if _broken_cond_notify_cnt > _broken_cond_notify_max:
        return
    if _broken_cond_notify_cnt == 1:
        message = (f"Config error: {kind} '{name}' is disabled. "
                    f"{exc.__class__.__name__}: {exc}. "
                    f'Run "toshy-services-log" for details.')
    else:
        message = ('Config error: more than one keymap/modmap conditional is '
                    'disabled. Run "toshy-services-log" for the full list.')
    ntfy.send_notification(message=message, urgency='critical', replace_previous=False)


on_conditional_error(_on_broken_conditional)



def isKBtype(kbtype: str, map=None):
    # guard against failure to give valid type arg (we don't need to casefold anything with this)
    if kbtype not in ['IBM', 'Chromebook', 'Windows', 'Apple']:
        raise ValueError(f"Invalid type given to isKBtype() function: '{kbtype}'"
                f'\n\t Valid keyboard types (case sensitive): IBM | Chromebook | Windows | Apple')
    def _isKBtype(ctx: KeyContext):
        # debug(f"KBTYPE: '{KBTYPE}' | isKBtype check from map: '{map}'")
        return kbtype == KBTYPE
    return _isKBtype


kbtype_cache_dct = {}


def getKBtype(ctx: KeyContext):
    """
    ### Get the keyboard type string for the current device

    #### Valid Types

    - IBM | Chromebook | Windows | Apple

    #### Hierarchy of validations:

    - Check if a forced override of keyboard type is applied by user preference.
    - Check cache dictionary for device name stored from previous run of function.
    - Check if the device name is in the keyboards_UserCustom_dct dictionary.
    - Check if the device name matches any keyboard type list.
    - Check if any keyboard type string is found in the device name string.
    - Check if the device name indicates a "Windows" keyboard by excluding other types.
    """

    valid_kbtypes = ['IBM', 'Chromebook', 'Windows', 'Apple']

    # debug(f"Entering getKBtype with override value: '{cnfg.override_kbtype}'")
    global KBTYPE
    kbd_dev_name = ctx.device_name

    def log_kbtype(msg, cache_dev):
        debug(f"KBTYPE: '{KBTYPE}' | {msg}: '{kbd_dev_name}'")
        if cache_dev:
            kbtype_cache_dct[kbd_dev_name] = (KBTYPE, msg)

    # If user wants to override, apply override and return.
    # Breaks per-device adaptatation capability while engaged!
    if cnfg.override_kbtype in valid_kbtypes:
        KBTYPE = cnfg.override_kbtype
        log_kbtype(f"WARNING: Override applied! Dev", cache_dev=False)
        return

    # Check in the kbtype cache dict for the device
    if kbd_dev_name in kbtype_cache_dct:
        KBTYPE, cached_msg = kbtype_cache_dct[kbd_dev_name]
        log_kbtype(f'(CACHED) {cached_msg}', cache_dev=False)
        return

    kbd_dev_name_cf = ctx.device_name.casefold()

    # Check if there is a custom type for the device
    custom_kbtype = kbds_UserCustom_dct_cf.get(kbd_dev_name_cf, '')
    if custom_kbtype and custom_kbtype in valid_kbtypes:
        KBTYPE = custom_kbtype
        log_kbtype('Custom type for dev', cache_dev=True)
        return

    # Check against the keyboard type lists
    for kbtype, regex_lst in kbtype_lists_rgx.items():
        for rgx in regex_lst:
            if rgx.search(kbd_dev_name_cf):
                KBTYPE = kbtype
                log_kbtype('Rgx matched on dev', cache_dev=True)
                return

    # Check if any keyboard type string is found in the device name
    for kbtype in ['IBM', 'Chromebook', 'Windows', 'Apple']:
        if kbtype.casefold() in kbd_dev_name_cf:
            KBTYPE = kbtype
            log_kbtype('Type in dev name', cache_dev=True)
            return

    # Check if the device name indicates a "Windows" keyboard
    if ('windows' not in kbd_dev_name_cf
        and not not_win_type_rgx.search(kbd_dev_name_cf)
        and not all_kbds_rgx.search(kbd_dev_name_cf) ):
        KBTYPE = 'Windows'
        log_kbtype('Default type for dev', cache_dev=True)
        return

    # Default to None if no matching keyboard type is found
    KBTYPE = 'unidentified'
    error(f"KBTYPE: '{KBTYPE}' | Dev fell through all checks: '{kbd_dev_name}'")



def isDoubleTap(dt_combo):
    """
    VERY EXPERIMENTAL!!!

    Simplistic detection of double-tap of a key or combo.

    BLOCKS single-tap function, if used with a single key as the input, but the
    'normal' (non-modifier) key of a combo will still be usable when used by
    itself as a non-double-tapped key press.

    Example: 'RC-CapsLock' will respond when "Cmd" key (under Toshy remapping)
    is held and CapsLock key is double-tapped. Nothing will happen if
    Cmd+CapsLock is pressed without double-tapping CapsLock key within the
    configured time interval. But the CapsLock key will still work by itself.

    If double-tap input "combo" is just 'CapsLock', the functioning of a single-tap
    CapsLock key press will be BLOCKED. Nothing will happen unless the key is
    double-tapped within the configured time interval.

    Only cares about the 'real' key in a combo of Mods+key, like in the example
    above with 'RC-CapsLock'.

    The proper way to do this would be inside the keymapper, in the async event loop
    that deals with input/output functions.
    """
    def _isDoubleTap():
        global tapTime1
        global tapInterval
        global tapCount
        global last_dt_combo
        _tapTime = time.time()
        # This first "if" block has a logic defect, if a different key in the
        # same keymap is also set up to send the same "dt_combo" value.
        if tapCount == 1 and last_dt_combo != dt_combo:
            debug(f'## isDoubleTap: \n\tDifferent combo: \n\t{last_dt_combo, dt_combo=}')
            last_dt_combo = None
            tapCount = 0
        # 2nd tap beyond time interval? Treat as new double-tap cycle.
        if tapCount == 1 and _tapTime - tapTime1 >= tapInterval:
            debug(f'## isDoubleTap: \n\tTime diff (too long): \n\t{_tapTime - tapTime1=}')
            tapCount = 0
        # Try to keep held key from producing repeats of dt_combo.
        # If repeat rate very slow or delay very short, this won't work well.
        if tapCount == 1 and _tapTime - tapTime1 < 0.07:
            debug(f'## isDoubleTap: \n\tTime diff (too short): \n\t{_tapTime - tapTime1=}')
            tapCount = 0
            return None
        # 2nd tap within interval window? Reset cycle & send dt_combo.
        if tapCount == 1 and _tapTime - tapTime1 < tapInterval:
            debug(f'## isDoubleTap: \n\tTime diff (just right): \n\t{_tapTime - tapTime1=}')
            tapCount = 0
            tapTime1 = 0.0
            return dt_combo
        # New cycle? Set count = 1, tapTime1 = now. Send nothing.
        if tapCount == 0:
            debug(f'## isDoubleTap: \n\tTime diff (1st cycle): \n\t{_tapTime - tapTime1=}')
            last_dt_combo = dt_combo
            tapCount = 1
            tapTime1 = _tapTime
            return None
    return _isDoubleTap




def macro_tester():
    """Type out a macro with useful info and a Unicode test.
        WARNING: Safe only for use in apps that accept text blocks/typing of many characters.
        Character marker in front of each line is a canary to see if Combo outputs are
        being corrected for the layout, not just strings going through ST()."""
    def _macro_tester(ctx: KeyContext):
        return [
            C("Enter"),
            C("o"), ST(f" Class: '{ctx.wm_class}'"),                                C("Enter"),
            C("o"), ST(f" Title: '{ctx.wm_name}'"),                                 C("Enter"),
            C("o"), ST(f" Keybd: '{ctx.device_name}'"),                             C("Enter"),
            C("o"), ST(f" Keyboard type: '{KBTYPE}'"),                              C("Enter"),
            C("o"), ST(f" Active Layout: '{current_layout_name()}'"),               C("Enter"),
            C("o"), ST(f" Shift timing test: 12345 !@#$% |\\ !!!!!!"),              C("Enter"),
            C("o"), ST(f" Unicode req's Shift+Ctrl+U shortcut (ibus, fcitx5)"),     C("Enter"),
            C("o"), ST(f" Unicode test: "), UCS("🌹—€—\u2021—ÿ—\U00002021"),        C("Enter"),
            # C("Enter"),
        ]
    return _macro_tester


def is_valid_command(command):
    """Check if the command path is valid and executable"""
    return command and os.path.isfile(command) and os.access(command, os.X_OK)


# Dialogs go through 'toshy_common/dialog_helper.py', which picks the tool (zenity-gtk,
# zenity, qarma, kdialog, xmessage) for each dialog. Probe the zenity-family tools here,
# once and bounded, so a dialog from a key combo never waits for a probe.
_dialog_tool = dialog_helper.prepare_dialog_tools()
if _dialog_tool:
    debug(f"Dialog tool for the diagnostic dialog: '{_dialog_tool.path}'")
else:
    error('ERR: No dialog tool (zenity, qarma, kdialog, xmessage)! Diagnostic dialog not available!')

# Older names, kept for user code in the slices below that may still read them. Toshy's own
# dialogs no longer use them. ('kdialog_cmd' stays None: the helper picks kdialog itself.)
# They follow the helper's order (zenity-gtk, zenity, qarma), so they name the tool its
# dialogs use, and 'zenity_is_qarma' is the helper's answer for that program (True for a
# 'zenity' that is really qarma).
kdialog_cmd = None
zenity_cmd, zenity_is_qarma, zenity_icon_option = dialog_helper.legacy_zenity_names(
    'toshy_app_icon_rainbow')


def notify_context():
    """pop up a dialog with context info"""
    def _notify_context(ctx: KeyContext):

        # Outside values (window class and title, device name, detected environment) are
        # made ASCII first where the locale needs it (that maps arrows and guillemets to
        # '->', '<<' and so on), then escaped, cut to length and made printable for every
        # dialog tool, so nothing after the escaping can put a raw '<' or '&' into markup.
        def esc(value):
            if isinstance(value, str):
                value = sanitize_text(value)
            return dialog_helper.escape_markup(value)

        nwln_str        = '\n'

        ctx_clas        = ctx.wm_class
        ctx_name        = ctx.wm_name
        ctx_devn        = ctx.device_name

        message         = (
            f"<tt>"
            f"<b>Class:</b> '{esc(ctx_clas)}' {nwln_str}"
            f"<b>Title:</b> '{esc(ctx_name)}' {nwln_str}"
            f"{nwln_str}"
            f"<b>Input keyboard name:</b> '{esc(ctx_devn)}' {nwln_str}"
            f"<b>Device seen as type:</b> '{esc(KBTYPE)}' {nwln_str}"
            f"<b>Active keybd layout:</b> '{esc(current_layout_name())}' {nwln_str}"
            f"{nwln_str}"
            f"<b>Toshy (barebones) config sees this environment:</b>  {nwln_str}"
            f"<b> • DISTRO_ID ____________</b> '{esc(DISTRO_ID)}' {nwln_str}"
            f"<b> • DISTRO_VER ___________</b> '{esc(DISTRO_VER)}' {nwln_str}"
            f"<b> • VARIANT_ID ___________</b> '{esc(VARIANT_ID)}' {nwln_str}"
            f"<b> • SESSION_TYPE _________</b> '{esc(SESSION_TYPE)}' {nwln_str}"
            f"<b> • WINDOW_MGR ___________</b> '{esc(WINDOW_MGR)}' {nwln_str}"
            f"<b> • DESKTOP_ENV __________</b> '{esc(DESKTOP_ENV)}' {nwln_str}"
            f"<b> • DE_MAJ_VER ___________</b> '{esc(DE_MAJ_VER)}' {nwln_str}"
            f"{nwln_str}"
            f"<b> __________________________________________________ </b>{nwln_str}"
            f"<i>Keyboard shortcuts (Ctrl+C/Cmd+C) may not work here.</i>{nwln_str}"
            f"<i>Select text with mouse. Triple-click to select all. </i>{nwln_str}"
            f"<i>Right-click with mouse and choose 'Copy' from menu. </i>{nwln_str}"
            f"</tt>"
        )

        # Sanitize Unicode characters in dialog text if locale does not support. The values
        # are done already; this is for the fixed text, which must not use a character that
        # sanitize_text() turns into '<', '>' or '&' (tests/test_dialog_helper.py checks).
        sane_message = sanitize_text(message)

        # Detached: returns at once and never raises; how the dialog ended is logged.
        dialog_result = dialog_helper.show_dialog(
            dialog_helper.KIND_INFO, 'Toshy Context Info', sane_message, markup=True,
            no_wrap=True, icon_name='toshy_app_icon_rainbow', cwd=icons_dir)
        if dialog_result.status == dialog_helper.STATUS_NO_TOOL:
            error('ERR: Diagnostic dialog not available. Necessary commands missing.')
        elif not dialog_result.dialog_started:
            error('ERR: Diagnostic dialog could not be started. The terminal log has the content.')

        # Also send diagnostics to verbose debug logging, in case the dialog doesn't work.
        # Trim the last 4 lines (dialog-only hints) for terminal output
        term_message = nwln_str.join(message.split(nwln_str)[:-4])
        rendered_message = render_pango_text(term_message, nwln_str)
        diag_block = (
            f"\n{'=' * 50}\n"
            f"  Toshy Context Info (diagnostic dialog content)\n"
            f"{'=' * 50}\n"
            f"{rendered_message}\n"
        )
        debug(f"\n{textwrap.indent(diag_block, ' ' * 5)}\n")

        # Optionally, also send a system notification:
        # ntfy.send_notification(message)
    return _notify_context



# Suggested location for adding custom functions for personal use.
###################################################################################################
###  SLICE_MARK_START: user_custom_functions  ###  EDITS OUTSIDE THESE MARKS WILL BE LOST ON UPGRADE



###  SLICE_MARK_END: user_custom_functions  ###  EDITS OUTSIDE THESE MARKS WILL BE LOST ON UPGRADE
###################################################################################################



###################################  MULTI-TAP  ####################################
###                                                                              ###
###                                                                              ###
###    ███    ███ ██    ██ ██      ████████ ██       ████████  █████  ██████     ###
###    ████  ████ ██    ██ ██         ██    ██          ██    ██   ██ ██   ██    ###
###    ██ ████ ██ ██    ██ ██         ██    ██ █████    ██    ███████ ██████     ###
###    ██  ██  ██ ██    ██ ██         ██    ██          ██    ██   ██ ██         ###
###    ██      ██  ██████  ███████    ██    ██          ██    ██   ██ ██         ###
###                                                                              ###
###                                                                              ###
####################################################################################
# Multi-tap combo actions now live inside the keymapper. The MultiTap()
# descriptor class (and its deprecated isMultiTap() alias) arrives through the
# `from xwaykeyz.config_api import *` star import at the top of this file, and
# all tap counting, timing, and action emission happens in xwaykeyz.
#
# Multi-tap timing values are now ordinary timeout keys. Set them globally or
# per-condition with the overloaded keymapper API call:
#
#   timeouts(tap_interval=0.3, min_tap_delay=0.1)                   # global
#   timeouts(tap_interval=0.4, when=lambda ctx: ..., name="slower") # per-app
#
# Defaults: tap_interval 0.25 sec, min_tap_delay 0.07 sec.


def multitap_config(tap_interval=None, min_tap_delay=None):
    """DEPRECATED shim retained for user config slices that call it.

    Multi-tap timing now goes through the keymapper's timeouts() API; this
    simply forwards the two values at global scope. The keymapper validates
    the ranges (tap_interval 0.15-1.5 sec, min_tap_delay 0.05-0.5 sec) and
    clamps min_tap_delay below tap_interval, as this function used to.
    """
    debug("## multitap_config: DEPRECATED, use "
            "timeouts(tap_interval=..., min_tap_delay=...) instead")
    timeouts(tap_interval=tap_interval, min_tap_delay=min_tap_delay)



###################################################################################################
###  SLICE_MARK_START: barebones_user_cfg  ###  EDITS OUTSIDE THESE MARKS WILL BE LOST ON UPGRADE

# Keymaps can be here, or in the nearly empty file 'my_keymaps.py' beside this one (see below).


###  SLICE_MARK_END: barebones_user_cfg  ###  EDITS OUTSIDE THESE MARKS WILL BE LOST ON UPGRADE
###################################################################################################


def load_keymaps_file(file_name):
    """Run a file from the config folder here, as if its text were in this config: it knows every name
    above. A missing file is named in the log and skipped. An error in it stops the config."""
    file_path = os.path.join(current_folder_path, file_name)
    if os.path.splitext(file_name)[0] in sys.modules:
        debug(f"Not loaded a second time, a slice imports it already: '{file_path}'", ctx="CG")
    elif os.path.isfile(file_path):
        include(file_path)
    else:
        warn(f"Going on without a keymaps file that is not there: '{file_path}'", ctx="CG")


# Your own keymaps, in the file 'my_keymaps.py' beside this one. The slice above comes first: where
# both have the same shortcut, the slice's is used. A devices_api() call belongs in the
# 'keymapper_api' slice: in 'my_keymaps.py' it would replace the built-in handheld devices entries.
load_keymaps_file('my_keymaps.py')


keymap("Diagnostics (MultiTap)", {

    C("Shift-Alt-RC-i"): MultiTap(
                            # tap_1_action=None,  # Block single tap
                            tap_1_action=C("Shift-Alt-C-i"),    # Keep original single-tap combo
                            tap_2_action=notify_context,
                        ),

    C("Shift-Alt-RC-h"): MultiTap(
                            tap_1_action=C("Shift-Alt-C-h"),    # Keep original single-tap combo
                            tap_2_action=notify_context,
                            tap_3_action=lambda: print("\nTriple tap!\n"),  # Shows in terminal
                        ),

    C("Shift-Alt-RC-t"): MultiTap(
                            tap_1_action=C("C-n"),          # Test single-tap by opening new window
                            tap_2_action=macro_tester,      # Types out a long test macro text
                            tap_3_action=[
                                ST("You tapped Shift-Alt-C-t 3 times!!!"),
                                C("Enter"), C("Enter")],
                            tap_4_action=[
                                ST("You tapped Shift-Alt-C-t 4 times!!!!"),
                                C("Enter"), C("Enter")],
                            tap_5_action=[
                                ST("You tapped Shift-Alt-C-t 5 times!!!!!"),
                                C("Enter"), C("Enter")],
                        ),

}, when = lambda _: True)


# keymap("Diagnostics (isDoubleTap)", {
#     C("Shift-Alt-RC-i"):        isDoubleTap(notify_context),    # Diagnostic dialog (primary)
#     C("Shift-Alt-RC-h"):        isDoubleTap(notify_context),    # Diagnostic dialog (alternate)
#     C("Shift-Alt-RC-t"):        isDoubleTap(macro_tester),      # Type out test macro
# }, when = lambda _: True is True)
