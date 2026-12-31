#!/usr/bin/env python3
# -*- coding: utf-8 -*-
__version__ = '20261230'

# Indicator tray icon menu app for Toshy, using pygobject/gi
TOSHY_PART      = 'tray'   # CUSTOMIZE TO SPECIFIC TOSHY COMPONENT! (gui, tray, config)
TOSHY_PART_NAME = 'Toshy Tray Icon App'
APP_VERSION     = __version__

# -------- COMMON COMPONENTS --------------------------------------------------

import os
import sys
import time
import shutil
import threading
import subprocess

from subprocess import DEVNULL, PIPE

from toshy_common.stdio_fence import harden_stdio
harden_stdio()      # first, before any output: no message can raise UnicodeEncodeError
from toshy_common.overlay_context import (
    OverlayFlag,
    OVL_METADATA,
    OVL_PRESET_FULL,
    OVL_PRESET_MINIMAL,
    OVL_PRESET_NONE,
    get_flag_parent,
)
from toshy_common.proc_launcher import launch_detached


# Check for accessibility support before importing GTK
def is_a11y_available():
    try:
        # D-Bus query to check whether a11y support is present:
        # gdbus introspect --session --dest org.a11y.Bus --object-path /org/a11y/bus
        result = subprocess.run([
            'gdbus', 'introspect', '--session',
            '--dest', 'org.a11y.Bus',
            '--object-path', '/org/a11y/bus'
        ], capture_output=True, timeout=2)
        return result.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


if not is_a11y_available():
    os.environ['GTK_A11Y'] = 'none'
    os.environ['NO_AT_BRIDGE'] = '1'

# Initialize Toshy runtime before other imports
from toshy_common.runtime_utils import initialize_toshy_runtime
runtime = initialize_toshy_runtime()

# Local imports
import toshy_common.terminal_utils as term_utils
from toshy_common import logger
from toshy_common.logger import *
from toshy_common.env_context import detect_environment
from toshy_common.settings_class import Settings
from toshy_common.modifier_modes import CAPSLOCK_MODES, CAPSLOCK_MODE_LABELS
from toshy_common.tray_icons import (
    NO_ICON_STEPS_DESKTOPS, NO_SYMBOLIC_ICON_DESKTOPS, TRAY_ICON_NAMES, TRAY_ICON_SETS,
    TRAY_ICON_SET_LABELS, resolve_icon_set, tray_icon_name)
from toshy_common.process_manager import ProcessManager
from toshy_common.service_manager import ServiceManager
from toshy_common import autostart_manager
from toshy_common.monitoring import SettingsMonitor, ServiceMonitor

# Make process manager global
process_mgr = None

logger.FLUSH        = True
logger.VERBOSE      = False


###############################################################################
# -------- TOSHY TRAY SPECIFIC COMPONENTS -------------------------------------
###############################################################################

def exit_without_library(library, package_names, missing_err):
    """Say why there is no tray icon, in the terminal and as one notification (the tray is mostly
    started at login, where nobody sees the terminal output), and end. Nothing restarts it."""
    message = (f"The Toshy tray icon needs {library}, which cannot be loaded here.\n"
                "Remapping is not affected, and the Toshy Preferences app has the same options.\n"
                "To stop this message at login, switch off 'Autoload Tray Icon' there.\n"
                f"Package names to look for: {package_names}.")
    print(f"{message}\nThe error was: {missing_err}", file=sys.stderr, flush=True)
    from toshy_common.notification_manager import NotificationManager
    try:
        ntfy = NotificationManager('toshy_app_icon_rainbow', title='Toshy Alert (Tray)')
        ntfy.send_notification(message, urgency='critical')
    except OSError as ntfy_err:
        print(f"Could not show this as a notification: {ntfy_err}", file=sys.stderr)
    sys.exit(1)


# What we need for the indicator tray icon and menu
import gi.repository
try:
    gi.require_version('Gtk', '3.0')
except ValueError as gtk_err:
    exit_without_library('GTK 3', "'gtk3', 'gir1.2-gtk-3.0', 'typelib-1_0-Gtk-3_0'", gtk_err)

try:
    gi.require_version('AyatanaAppIndicator3', '0.1')
    from gi.repository import AyatanaAppIndicator3 as AppIndicator3
except (ValueError, ImportError) as e:
    # debug(f'ImportError: Falling back on AppIndicator3 instead of AyatanaAppIndicator3.')
    try:
        gi.require_version('AppIndicator3', '0.1')
        from gi.repository import AppIndicator3
    except (ValueError, ImportError) as indicator_err:
        exit_without_library(
            'the AppIndicator library',
            "'libayatana-appindicator', 'libappindicator-gtk3', 'libayatana-appindicator3-gir', "
            "'gir1.2-ayatanaappindicator3-0.1', 'typelib-1_0-AyatanaAppIndicator3-0_1'",
            indicator_err)

from gi.repository import Gtk, GLib


# Define some globals for the commands run by menu items

# assets_path         = os.path.join(current_folder_path, 'assets')
# icon_file_active    = os.path.join(assets_path, "toshy_app_icon_rainbow.svg")
# icon_file_grayscale = os.path.join(assets_path, "toshy_tray_undefined_color.svg")
# icon_file_inverse   = os.path.join(assets_path, "toshy_tray_inactive_color.svg")

# Fix for Solus Budgie failing to show proper icons when using full path. Use base file name string.
# Icon files will all be copied into the local-share-icons location to make this work. 
# These are for notifications. The tray icon's own names come from 'toshy_common/tray_icons.py'.
icon_file_active                = "toshy_app_icon_rainbow"
icon_file_grayscale             = "toshy_tray_undefined_color"
icon_file_inverse               = "toshy_tray_inactive_color"


# Detect the environment at module load time
env_ctx         = detect_environment()


# =============================================================================
# ENVIRONMENT-SPECIFIC ADJUSTMENTS
# =============================================================================

def show_cinnamon_wayland_warning():
    """Show async warning dialog about Cinnamon Wayland tray menu bugs."""
    warning_title = "Cinnamon Wayland: Known Tray Menu Bugs"
    warning_text  = (
        "Cinnamon's Wayland session has bugs affecting tray icon menus:\n\n"
        "• Menu appears in wrong location (top-left instead of near icon)\n"
        "• Menu stops appearing after first use\n\n"
        "This is a Cinnamon compositor bug, not a Toshy issue.\n\n"
        "<b>Alternatives:</b>\n"
        "• Use the Toshy Preferences app instead (has all the same options)\n"
        "• Restart the tray icon via app menu: \"Toshy Tray Icon\"\n"
        "• From terminal: <tt>toshy-tray</tt> (the terminal can then be closed)"
    )

    cmd_lst = [
        'zenity',
        '--warning',
        '--title', warning_title,
        '--text', warning_text,
        '--width', '500',
        '--no-wrap',
    ]

    if not launch_detached(cmd_lst, stdout=DEVNULL, stderr=DEVNULL):
        error("Cinnamon Wayland has known bugs affecting tray icon menus (zenity not available).")


def cinnamon_version_below(threshold_tup) -> bool:
    """Compare the running Cinnamon version (from 'cinnamon --version',
    e.g. 'Cinnamon 6.6.9') against a (major, minor) threshold. Returns
    True when the version is known and BELOW the threshold; also returns
    True when the version cannot be determined, so version-gated warnings
    err toward still showing."""
    try:
        proc = subprocess.run(['cinnamon', '--version'],
                                capture_output=True, text=True, timeout=5)
        version_str = proc.stdout.strip().split()[-1]
        parts_lst = version_str.split('.')
        version_tup = (int(parts_lst[0]), int(parts_lst[1]))
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return True     # unknown version: keep showing the warning
    return version_tup < threshold_tup


# Cinnamon Wayland: Show warning about known tray menu bugs.
# Cinnamon 6.8 ships the Wayland popup mapping fixes ("Proper mapping
# (sizing and positioning) for new windows, applet popup menus and
# context menus" -- Mint blog, next release scheduled around Christmas
# 2026), so the warning is gated to versions below 6.8. If the fix turns
# out incomplete, lower/adjust the threshold or remove the gate.
if (env_ctx.DESKTOP_ENV == 'cinnamon' and env_ctx.SESSION_TYPE == 'wayland'
        and cinnamon_version_below((6, 8))):
    show_cinnamon_wayland_warning()


loop = None

# Settings class object setup
config_dir_path = runtime.config_dir
cnfg = Settings(config_dir_path)
cnfg.watch_database()   # start watching the preferences file for changes

# Notification handler object setup
from toshy_common.notification_manager import NotificationManager
ntfy = NotificationManager(icon_file_active, title='Toshy Alert (Tray)')

# Service manager instance
service_manager = ServiceManager(ntfy, icon_file_active, icon_file_inverse, icon_file_grayscale)


sysctl_cmd      = f"{shutil.which('systemctl')}"
user_sysctl     = f'{sysctl_cmd} --user'


# -------- CREATE MENU --------------------------------------------------------

main_menu = Gtk.Menu()
# Add menu items here using Gtk.MenuItem and Gtk.ImageMenuItem

# Only systemd can tell the tray how the Toshy services are doing
tray_gets_status = bool(runtime.is_systemd and shutil.which('systemctl'))
tray_icon_state  = 'undefined'      # until the first report from the service monitor

# The preference ('auto' or a set) the icon is made with below, and the one chosen last
tray_icon_set_shown     = cnfg.get_tray_icon_set(env_ctx.DESKTOP_ENV)
tray_icon_set_wanted    = tray_icon_set_shown
# The steps through the icons when the set changes (see start_icon_steps())
TRAY_ICON_STEP_MS       = 200
tray_icon_steps         = []        # icon names still to show
tray_icon_steps_timer   = None      # GLib source ID while the steps run

tray_indicator = AppIndicator3.Indicator.new(
    "Toshy Tray Icon Undefined",
    icon_name=tray_icon_name(
        cnfg.get_tray_icon_set(env_ctx.DESKTOP_ENV), env_ctx.DESKTOP_ENV, tray_gets_status, tray_icon_state),
    category=AppIndicator3.IndicatorCategory.APPLICATION_STATUS)
# A panel that started before the icon folder was made (first install) may not find the icons by
# name until the next login (LXQt). Same folder as in 'toshy-desktopapps-setup.sh'.
tray_indicator.set_icon_theme_path(
    os.path.join(os.path.expanduser('~'), '.local/share/icons/hicolor/scalable/apps'))
tray_indicator.set_status(AppIndicator3.IndicatorStatus.ACTIVE)
tray_indicator.set_menu(main_menu)
tray_indicator.set_title("Toshy Status Indicator") # try to set what might show in tooltip


def tray_icon_description():
    """The icon's text for screen readers"""
    if tray_gets_status:
        return f'Toshy Tray Icon {tray_icon_state.capitalize()}'
    return 'Toshy Tray Icon'


def show_state_icon():
    """Show the icon for the services' state in the chosen icon set, and end any steps"""
    global tray_icon_set_shown, tray_icon_set_wanted, tray_icon_steps_timer
    if tray_icon_steps_timer is not None:
        GLib.source_remove(tray_icon_steps_timer)
        tray_icon_steps_timer = None
    preference = cnfg.get_tray_icon_set(env_ctx.DESKTOP_ENV)
    tray_icon_set_shown = tray_icon_set_wanted = preference
    tray_indicator.set_icon_full(
        tray_icon_name(preference, env_ctx.DESKTOP_ENV, tray_gets_status, tray_icon_state),
        tray_icon_description())


def show_next_icon_step():
    """Timeout callback: the next icon of the steps, or the state's icon after the last one"""
    global tray_icon_steps_timer
    try:
        if tray_icon_steps:
            # The text stays the state's, so a screen reader does not hear of every step
            tray_indicator.set_icon_full(tray_icon_steps.pop(0), tray_icon_description())
            return True
    except Exception as step_err:
        error(f'Problem in the steps through the tray icons: {step_err}')
    tray_icon_steps_timer = None    # returning False ends it
    show_state_icon()
    return False


def start_icon_steps(preference):
    """A flourish for a new choice of the icon set: through the icons of the set shown so far, of
    those that were not chosen, and of the new one, to the state's icon. Also when both choices mean
    the same set ('auto' and 'color' on most desktops). Not on the desktops in
    NO_ICON_STEPS_DESKTOPS, nor when the desktop's animations are switched off."""
    global tray_icon_steps, tray_icon_steps_timer
    old_set = resolve_icon_set(tray_icon_set_shown, env_ctx.DESKTOP_ENV)
    new_set = resolve_icon_set(preference, env_ctx.DESKTOP_ENV)
    gtk_settings = Gtk.Settings.get_default()
    if preference == tray_icon_set_shown or env_ctx.DESKTOP_ENV in NO_ICON_STEPS_DESKTOPS or not gtk_settings \
            or not gtk_settings.get_property('gtk-enable-animations'):
        show_state_icon()
        return
    if tray_icon_steps_timer is not None:
        GLib.source_remove(tray_icon_steps_timer)
        tray_icon_steps_timer = None
    other_sets = [icon_set for icon_set in TRAY_ICON_NAMES if icon_set not in (old_set, new_set)
                    and resolve_icon_set(icon_set, env_ctx.DESKTOP_ENV) == icon_set]
    states = ['active', 'inactive', 'undefined']
    tray_icon_steps = []
    for icon_set in [old_set, *other_sets, new_set]:
        tray_icon_steps += [TRAY_ICON_NAMES[icon_set][state] for state in states]
        states.reverse()    # so that the next set starts with the same symbol
    tray_icon_steps_timer = GLib.timeout_add(TRAY_ICON_STEP_MS, show_next_icon_step)


def update_tray_icon(new_state=None, at_startup=False):
    """Follow a change of the services' state ('new_state') or of the icon set (without it).
    Main thread only: use GLib.idle_add()."""
    global tray_icon_state, tray_icon_set_wanted
    if new_state is not None:
        tray_icon_state = new_state
    preference = cnfg.get_tray_icon_set(env_ctx.DESKTOP_ENV)
    if preference != tray_icon_set_wanted and not at_startup:
        tray_icon_set_wanted = preference
        start_icon_steps(preference)
    elif tray_icon_steps_timer is None:
        show_state_icon()
    return False    # Don't repeat (GLib.idle_add)


# -------- MENU ACTION FUNCTIONS ----------------------------------------------


def fn_open_preferences(widget):
    if launch_detached(['toshy-gui']):
        return

    _ntfy_icon = icon_file_inverse
    _ntfy_msg  = ("The 'toshy-gui' utility is missing.\r"
                    "Please check your installation.")
    ntfy.send_notification(_ntfy_msg, _ntfy_icon, urgency='critical')

    _error_msg = ("The 'toshy-gui' utility is missing.\n"
                    "     Please check your installation.")
    error(f"{_error_msg}")


def fn_open_config_folder(widget):

    if not shutil.which('xdg-open'):
        _ntfy_icon = icon_file_inverse
        _ntfy_msg  = ("The 'xdg-open' utility is missing.\r"
                        "Try installing 'xdg-utils' package.")
        ntfy.send_notification(_ntfy_msg, _ntfy_icon, urgency='critical')
        _error_msg = ("The 'xdg-open' utility is missing.\n"
                        "     Try installing 'xdg-utils' package.")
        error(f"{_error_msg}")
        return

    # Sometimes xdg-open script is unpatched for Plasma 6 (e.g., Leap 16), so use kde-open instead
    opener_cmd = 'xdg-open'
    if env_ctx.DESKTOP_ENV == 'kde' and env_ctx.DE_MAJ_VER == '6' and shutil.which('kde-open'):
        opener_cmd = 'kde-open'

    launch_detached([opener_cmd, runtime.config_dir])


def fn_show_services_log(widget):
    try:
        term_utils.run_cmd_lst_in_terminal(['toshy-services-log'], desktop_env=env_ctx.DESKTOP_ENV)
    except term_utils.TerminalNotFoundError as term_err:
        # If we reach this, we failed to find a terminal app to use, so show a notification.
        _ntfy_icon_file = icon_file_inverse  # predefined path to icon file
        _ntfy_msg = str(term_err)
        ntfy.send_notification(_ntfy_msg, _ntfy_icon_file)


def fn_remove_tray_icon(widget):
    """End this tray icon app: the program ends when its main loop does"""
    process_mgr.remove_lockfile()
    loop.quit()


showing_a_setting = False       # True while an item is set below, which emits 'toggled' too


def for_user_changes(handler):
    """Decorator for 'toggled' handlers that save: not called when an item is only made to show a
    setting. By then the database watcher may have read a newer value, and the handler would take
    the older one for a choice of the user and store it over the newer one."""
    def call_for_user_changes(*args):
        if not showing_a_setting:
            handler(*args)
    return call_for_user_changes


def set_item_active_thread_safe(menu_item, state=True):
    """Make a menu item show a setting (thread-safe version). Its save handler is not called."""

    def do_set_active():
        global showing_a_setting
        showing_a_setting = True
        try:
            menu_item.set_active(state)
        finally:
            showing_a_setting = False
        return False  # Don't repeat
    
    # If we're in the main thread, set directly
    if threading.current_thread() is threading.main_thread():
        do_set_active()
    else:
        # Schedule for main thread
        GLib.idle_add(do_set_active)


# -------- MENU ITEMS --------------------------------------------------

if runtime.is_systemd:
    services_label_item = Gtk.MenuItem(label=" ---- Services Status ---- ")
    services_label_item.set_sensitive(False)
    main_menu.append(services_label_item)

    toshy_config_status_item = Gtk.MenuItem(    label="      Config: (?)")
    toshy_config_status_item.set_sensitive(False)
    main_menu.append(toshy_config_status_item)

    session_monitor_status_item = Gtk.MenuItem( label="     SessMon: (?)")
    session_monitor_status_item.set_sensitive(False)
    main_menu.append(session_monitor_status_item)


toshy_svc_config_unit_enabled   = autostart_manager.is_service_enabled("toshy-config.service", runtime)
toshy_svc_sessmon_unit_enabled  = autostart_manager.is_service_enabled("toshy-session-monitor.service", runtime)


autostart_toshy_switches        = 0     # goes up at the end of each switch made in this menu


def fn_toggle_toshy_svcs_autostart(widget):
    """Check the status of Toshy services, flip the status, change the menu item label"""
    global toshy_svc_config_unit_enabled, toshy_svc_sessmon_unit_enabled, autostart_toshy_switches

    if shutil.which('systemctl') and runtime.is_systemd:
        pass
    else:
        # If either 'systemctl' is missing or init is not 'systemd', immediately return
        return

    try:
        if widget.get_active():
            service_manager.enable_services()
        else:
            service_manager.disable_services()
    except subprocess.CalledProcessError as proc_err:
        debug(f"Error toggling Toshy systemd user services: {proc_err}")
    finally:
        autostart_toshy_switches += 1

    time.sleep(0.5)


if runtime.is_systemd:

    separator_above_svcs_item = Gtk.SeparatorMenuItem()
    main_menu.append(separator_above_svcs_item)  #-------------------------------------#

    restart_toshy_svcs_item = Gtk.MenuItem(label="Re/Start Toshy Services")
    # restart_toshy_svcs_item.connect("activate", fn_restart_toshy_services)
    restart_toshy_svcs_item.connect("activate", lambda widget: service_manager.restart_services())
    main_menu.append(restart_toshy_svcs_item)

    quit_toshy_svcs_item = Gtk.MenuItem(label="Stop Toshy Services")
    # quit_toshy_svcs_item.connect("activate", fn_stop_toshy_services)
    quit_toshy_svcs_item.connect("activate", lambda widget: service_manager.stop_services())
    main_menu.append(quit_toshy_svcs_item)

    separator_below_svcs_item = Gtk.SeparatorMenuItem()
    main_menu.append(separator_below_svcs_item)  #-------------------------------------#

restart_toshy_script_item = Gtk.MenuItem(label="Re/Start Config-Only")
# restart_toshy_script_item.connect("activate", fn_restart_toshy_config_only)
restart_toshy_script_item.connect("activate", lambda widget: service_manager.restart_config_only())
main_menu.append(restart_toshy_script_item)

stop_toshy_script_item = Gtk.MenuItem(label="Stop Config-Only")
# stop_toshy_script_item.connect("activate", fn_stop_toshy_config_only)
stop_toshy_script_item.connect("activate", lambda widget: service_manager.stop_config_only())
main_menu.append(stop_toshy_script_item)

separator_below_script_item = Gtk.SeparatorMenuItem()
main_menu.append(separator_below_script_item)  #-------------------------------------#

if not runtime.barebones_config:

    def load_prefs_submenu_settings():
        cnfg.load_settings()
        set_item_active_thread_safe(forced_numpad_item, cnfg.forced_numpad)
        set_item_active_thread_safe(altgr_on_menu_key_item, cnfg.altgr_on_menu_key)
        set_item_active_thread_safe(media_arrows_fix_item, cnfg.media_arrows_fix)
        set_item_active_thread_safe(multi_lang_item, cnfg.multi_lang)
        set_item_active_thread_safe(ST3_in_VSCode_item, cnfg.ST3_in_VSCode)
        set_item_active_thread_safe(Enter2Ent_Cmd_item, cnfg.Enter2Ent_Cmd)
        set_item_active_thread_safe(l_cmd_is_sup_and_cmd_item, cnfg.l_cmd_is_sup_and_cmd)
        set_item_active_thread_safe(l_opt_is_sup_and_opt_item, cnfg.l_opt_is_sup_and_opt)
        set_item_active_thread_safe(swap_spotlight_item, cnfg.swap_spotlight_and_input)

    @for_user_changes
    def save_prefs_settings(widget):
        items_dct = {
            'forced_numpad':        forced_numpad_item,
            'altgr_on_menu_key':    altgr_on_menu_key_item,
            'media_arrows_fix':     media_arrows_fix_item,
            'multi_lang':           multi_lang_item,
            'ST3_in_VSCode':        ST3_in_VSCode_item,
            'Enter2Ent_Cmd':        Enter2Ent_Cmd_item,
            'l_cmd_is_sup_and_cmd': l_cmd_is_sup_and_cmd_item,
            'l_opt_is_sup_and_opt': l_opt_is_sup_and_opt_item,
            'swap_spotlight_and_input': swap_spotlight_item,
        }

        # Only the item that was switched: another one may not show a change by another program yet
        key     = next(key for key, item in items_dct.items() if item is widget)
        value   = widget.get_active()

        # No-change guard: programmatic updates (settings monitor echoes)
        # re-fire 'toggled' after cnfg already holds the value; saving
        # again would rewrite the DB and double the settings emission in
        # the config's verbose log.
        if getattr(cnfg, key) == value:
            return

        setattr(cnfg, key, value)

        cnfg.save_settings()
        GLib.idle_add(load_prefs_submenu_settings)  # Queue the update to run in GTK's main loop

    ###############################################################
    # Preferences submenu

    prefs_submenu = Gtk.Menu()
    prefs_submenu_item = Gtk.MenuItem(label="Preferences")
    prefs_submenu_item.set_submenu(prefs_submenu)
    main_menu.append(prefs_submenu_item)

    altgr_on_menu_key_item = Gtk.CheckMenuItem(label='Alt_Gr on Menu key')
    altgr_on_menu_key_item.set_active(cnfg.altgr_on_menu_key)
    altgr_on_menu_key_item.connect('toggled', save_prefs_settings)
    prefs_submenu.append(altgr_on_menu_key_item)

    multi_lang_item = Gtk.CheckMenuItem(label='Alt_Gr on Right Cmd')
    multi_lang_item.set_active(cnfg.multi_lang)
    multi_lang_item.connect('toggled', save_prefs_settings)
    prefs_submenu.append(multi_lang_item)

    Enter2Ent_Cmd_item = Gtk.CheckMenuItem(label='Enter is Enter & Cmd')
    Enter2Ent_Cmd_item.set_active(cnfg.Enter2Ent_Cmd)
    Enter2Ent_Cmd_item.connect('toggled', save_prefs_settings)
    prefs_submenu.append(Enter2Ent_Cmd_item)

    forced_numpad_item = Gtk.CheckMenuItem(label='Forced Numpad')
    forced_numpad_item.set_active(cnfg.forced_numpad)
    forced_numpad_item.connect('toggled', save_prefs_settings)
    prefs_submenu.append(forced_numpad_item)

    media_arrows_fix_item = Gtk.CheckMenuItem(label='Media Arrows Fix')
    media_arrows_fix_item.set_active(cnfg.media_arrows_fix)
    media_arrows_fix_item.connect('toggled', save_prefs_settings)
    prefs_submenu.append(media_arrows_fix_item)

    ST3_in_VSCode_item = Gtk.CheckMenuItem(label='Sublime3 in VSCode')
    ST3_in_VSCode_item.set_active(cnfg.ST3_in_VSCode)
    ST3_in_VSCode_item.connect('toggled', save_prefs_settings)
    prefs_submenu.append(ST3_in_VSCode_item)

    swap_spotlight_item = Gtk.CheckMenuItem(label='Swap Spotlight & Input Switch')
    swap_spotlight_item.set_active(cnfg.swap_spotlight_and_input)
    swap_spotlight_item.connect('toggled', save_prefs_settings)
    prefs_submenu.append(swap_spotlight_item)

    prefs_submenu.append(Gtk.SeparatorMenuItem())

    super_tap_passthru_label_item = Gtk.MenuItem(label='--- Super Tap Passthru ---')
    super_tap_passthru_label_item.set_sensitive(False)
    prefs_submenu.append(super_tap_passthru_label_item)

    l_opt_is_sup_and_opt_item = Gtk.CheckMenuItem(label='L_Opt is Super & Opt')
    l_opt_is_sup_and_opt_item.set_active(cnfg.l_opt_is_sup_and_opt)
    l_opt_is_sup_and_opt_item.connect('toggled', save_prefs_settings)
    prefs_submenu.append(l_opt_is_sup_and_opt_item)

    l_cmd_is_sup_and_cmd_item = Gtk.CheckMenuItem(label='L_Cmd is Super & Cmd')
    l_cmd_is_sup_and_cmd_item.set_active(cnfg.l_cmd_is_sup_and_cmd)
    l_cmd_is_sup_and_cmd_item.connect('toggled', save_prefs_settings)
    prefs_submenu.append(l_cmd_is_sup_and_cmd_item)

    # End of Preferences submenu
    ###############################################################


    ###############################################################
    # CapsLock submenu
    #
    # Radio button items for all the available CapsLock modes

    def load_capslock_mode_submenu_settings():
        cnfg.load_settings()
        active_item = capslock_mode_items_dct.get(cnfg.capslock_mode)
        if active_item:
            set_item_active_thread_safe(active_item, True)

    @for_user_changes
    def save_capslock_mode_setting(menu_item, mode):
        if not menu_item.get_active():
            return

        # Programmatic updates (settings monitor echoes, startup load) re-fire
        # 'toggled'; cnfg has already auto-reloaded by then, so a no-change
        # save here would just write the DB again and double the settings
        # emission in the config's verbose log.
        if cnfg.capslock_mode == mode:
            return

        cnfg.capslock_mode = mode
        cnfg.save_settings()
        load_capslock_mode_submenu_settings()

    # CapsLock Mode radio submenu (replaces legacy Caps2Cmd/Caps2Esc_Cmd toggles).
    # Items built from the canonical mode tuple; radio group provides exclusivity.
    capslock_mode_submenu = Gtk.Menu()
    capslock_mode_submenu_item = Gtk.MenuItem(label='CapsLock Mode')
    capslock_mode_submenu_item.set_submenu(capslock_mode_submenu)
    main_menu.append(capslock_mode_submenu_item)

    capslock_mode_items_dct = {}
    group_capslock_mode = None
    for caps_mode in CAPSLOCK_MODES:
        mode_label = CAPSLOCK_MODE_LABELS.get(caps_mode, caps_mode)
        mode_item = Gtk.RadioMenuItem.new_with_label(group_capslock_mode, mode_label)
        mode_item.connect('toggled', save_capslock_mode_setting, caps_mode)
        capslock_mode_submenu.append(mode_item)
        capslock_mode_items_dct[caps_mode] = mode_item
        if group_capslock_mode is None:
            group_capslock_mode = mode_item.get_group()

    # End of CapsLock submenu
    ###############################################################


    ###############################################################
    # Overlays submenu
    #
    # Built dynamically from OVL_METADATA so that adding a new overlay
    # flag requires only updating overlay_context.py — no changes here.
    #
    # All flags appear in the menu, including user flags. Users who add
    # custom overlay-tagged keymaps to their config can enable the matching
    # user flag from this menu without restarting the tray.

    overlay_items = {}    # {OverlayFlag: Gtk.CheckMenuItem} for state sync

    @for_user_changes
    def save_overlay_setting(widget, flag):
        """Toggle a single overlay flag bit and save to settings."""
        if widget.get_active():
            new_mask = cnfg.overlay_mask | flag
        else:
            new_mask = cnfg.overlay_mask & ~flag

        # No-change guard: see save_prefs_settings.
        if new_mask == cnfg.overlay_mask:
            return

        cnfg.overlay_mask = new_mask
        cnfg.save_settings()
        GLib.idle_add(load_overlay_submenu_settings)

    def apply_overlay_preset(widget, preset_value):
        """Replace the entire overlay mask with a preset value."""
        # No-change guard: see save_prefs_settings.
        if cnfg.overlay_mask == preset_value:
            return

        cnfg.overlay_mask = preset_value
        cnfg.save_settings()
        GLib.idle_add(load_overlay_submenu_settings)

    def load_overlay_submenu_settings():
        """Reload overlay checkbox states from settings.

        Also updates sensitivity for child flags — a child overlay is
        greyed out when its required parent is not enabled, signaling
        to the user that the child can't be activated independently.
        """
        cnfg.load_settings()
        for flag, item in overlay_items.items():
            set_item_active_thread_safe(item, bool(cnfg.overlay_mask & flag))
            parent = get_flag_parent(flag)
            if parent is not None:
                item.set_sensitive(bool(cnfg.overlay_mask & parent))

    overlays_submenu = Gtk.Menu()
    overlays_submenu_item = Gtk.MenuItem(label="Overlays")
    overlays_submenu_item.set_submenu(overlays_submenu)
    main_menu.append(overlays_submenu_item)

    # ─── Preset items at top of submenu ───
    # One-click switches that replace the entire mask. Not radio items —
    # presets just set the mask; users can then toggle individual flags
    # without "leaving" any preset.

    preset_full_item = Gtk.MenuItem(label="Preset: Full (all built-ins on)")
    preset_full_item.connect('activate', apply_overlay_preset, OVL_PRESET_FULL)
    overlays_submenu.append(preset_full_item)

    preset_minimal_item = Gtk.MenuItem(label="Preset: Minimal (terminal only)")
    preset_minimal_item.connect('activate', apply_overlay_preset, OVL_PRESET_MINIMAL)
    overlays_submenu.append(preset_minimal_item)

    preset_none_item = Gtk.MenuItem(label="Preset: None (everything off)")
    preset_none_item.connect('activate', apply_overlay_preset, OVL_PRESET_NONE)
    overlays_submenu.append(preset_none_item)

    separator_below_presets_item = Gtk.SeparatorMenuItem()
    overlays_submenu.append(separator_below_presets_item)  #-------------------------#

    # ─── Individual flag toggles ───
    # Built from metadata in declaration order. All flags shown — users
    # who don't use the user slots can simply ignore them.

    for _flag, _display_name, _description in OVL_METADATA:
        _item = Gtk.CheckMenuItem(label=_display_name)
        _item.connect('toggled', save_overlay_setting, _flag)
        overlays_submenu.append(_item)
        overlay_items[_flag] = _item

    # separator_below_overlays_submenu_item = Gtk.SeparatorMenuItem()
    # menu.append(separator_below_overlays_submenu_item)  #-------------------------#

    # End of Overlays submenu
    ###############################################################


    def load_optspec_layout_submenu_settings():
        cnfg.load_settings()
        layout = cnfg.optspec_layout
        if   layout == 'US':            set_item_active_thread_safe(optspec_us_item, True)
        elif layout == 'ABC':           set_item_active_thread_safe(optspec_abc_extended_item, True)
        elif layout == 'Disabled':      set_item_active_thread_safe(optspec_disabled_item, True)

    @for_user_changes
    def save_optspec_layout_setting(menu_item, layout):
        if not menu_item.get_active():
            return

        # No-change guard: programmatic updates (startup load, settings
        # monitor echoes) re-fire 'toggled' after cnfg already holds the
        # value; saving again would rewrite the DB and double the settings
        # emission in the config's verbose log.
        if cnfg.optspec_layout == layout:
            return

        cnfg.optspec_layout = layout
        cnfg.save_settings()
        load_optspec_layout_submenu_settings()

    # OptSpec layout submenu
    optspec_layout_submenu = Gtk.Menu()
    optspec_layout_item = Gtk.MenuItem(label='OptSpec Layout')
    optspec_layout_item.set_submenu(optspec_layout_submenu)
    main_menu.append(optspec_layout_item)

    # Create submenu items using RadioMenuItem
    group_optspec = None
    optspec_us_item = Gtk.RadioMenuItem.new_with_label(group_optspec, 'US')
    optspec_us_item.connect('toggled', save_optspec_layout_setting, 'US')
    optspec_layout_submenu.append(optspec_us_item)
    group_optspec = optspec_us_item.get_group()

    optspec_abc_extended_item = Gtk.RadioMenuItem.new_with_label(group_optspec, 'ABC Extended')
    optspec_abc_extended_item.connect('toggled', save_optspec_layout_setting, 'ABC')
    optspec_layout_submenu.append(optspec_abc_extended_item)

    optspec_disabled_item = Gtk.RadioMenuItem.new_with_label(group_optspec, 'Disabled*')
    optspec_disabled_item.connect('toggled', save_optspec_layout_setting, 'Disabled')
    optspec_layout_submenu.append(optspec_disabled_item)


    def load_kbtype_submenu_settings():
        cnfg.load_settings()
        kbtype = cnfg.override_kbtype
        if kbtype == 'Auto-Adapt':      set_item_active_thread_safe(kbtype_auto_adapt_item, True)
        elif kbtype == 'Apple':         set_item_active_thread_safe(kbtype_apple_item, True)
        elif kbtype == 'Chromebook':    set_item_active_thread_safe(kbtype_chromebook_item, True)
        elif kbtype == 'IBM':           set_item_active_thread_safe(kbtype_ibm_item, True)
        elif kbtype == 'Windows':       set_item_active_thread_safe(kbtype_windows_item, True)

    @for_user_changes
    def save_kbtype_setting(menu_item, kbtype):
        if not menu_item.get_active():
            return

        # No-change guard: also prevents the critical notification below
        # from re-firing on startup load or settings monitor echoes.
        if cnfg.override_kbtype == kbtype:
            return

        cnfg.override_kbtype = kbtype
        cnfg.save_settings()

        GLib.idle_add(load_kbtype_submenu_settings)

        valid_kbtypes = ['Apple', 'Chromebook', 'IBM', 'Windows']
        if cnfg.override_kbtype in valid_kbtypes:
            message = ('Overriding keyboard type disables auto-adaptation.\r'
                    'This is meant as a temporary fix only! See README.')
            ntfy.send_notification(message, icon_file_grayscale, urgency='critical')

    ###############################################################
    # Keyboard Type submenu
    kbtype_submenu = Gtk.Menu()
    kbtype_item = Gtk.MenuItem(label='Keyboard Type')
    kbtype_item.set_submenu(kbtype_submenu)
    main_menu.append(kbtype_item)

    # create submenu items using RadioMenuItem
    group_kbtype = None
    kbtype_auto_adapt_item = Gtk.RadioMenuItem.new_with_label(group_kbtype, 'Auto-Adapt*')
    kbtype_auto_adapt_item.connect('toggled', save_kbtype_setting, 'Auto-Adapt')
    kbtype_submenu.append(kbtype_auto_adapt_item)
    group_kbtype = kbtype_auto_adapt_item.get_group()

    kbtype_apple_item = Gtk.RadioMenuItem.new_with_label(group_kbtype, 'Apple')
    kbtype_apple_item.connect('toggled', save_kbtype_setting, 'Apple')
    kbtype_submenu.append(kbtype_apple_item)

    kbtype_chromebook_item = Gtk.RadioMenuItem.new_with_label(group_kbtype, 'Chromebook')
    kbtype_chromebook_item.connect('toggled', save_kbtype_setting, 'Chromebook')
    kbtype_submenu.append(kbtype_chromebook_item)

    kbtype_ibm_item = Gtk.RadioMenuItem.new_with_label(group_kbtype, 'IBM')
    kbtype_ibm_item.connect('toggled', save_kbtype_setting, 'IBM')
    kbtype_submenu.append(kbtype_ibm_item)

    kbtype_windows_item = Gtk.RadioMenuItem.new_with_label(group_kbtype, 'Windows')
    kbtype_windows_item.connect('toggled', save_kbtype_setting, 'Windows')
    kbtype_submenu.append(kbtype_windows_item)

    separator_below_kbtype_submenu_item = Gtk.SeparatorMenuItem()
    main_menu.append(separator_below_kbtype_submenu_item)  #-------------------------------------#

###############################################################
# Tools submenu
tools_submenu   = Gtk.Menu()
tools_item      = Gtk.MenuItem(label='Tools')
tools_item.set_submenu(tools_submenu)
main_menu.append(tools_item)

if not runtime.barebones_config:

    preferences_item = Gtk.MenuItem(label="Open Preferences App")
    preferences_item.connect("activate", fn_open_preferences)
    tools_submenu.append(preferences_item)

open_config_folder_item = Gtk.MenuItem(label="Open Config Folder")
open_config_folder_item.connect("activate", fn_open_config_folder)
tools_submenu.append(open_config_folder_item)

if runtime.is_systemd:
    show_services_log_item = Gtk.MenuItem(label="Show Services Log")
    show_services_log_item.connect("activate", fn_show_services_log)
    tools_submenu.append(show_services_log_item)

separator_above_remove_icon_item = Gtk.SeparatorMenuItem()
main_menu.append(separator_above_remove_icon_item)  #-------------------------------------#


def load_autoload_tray_icon_setting():
    cnfg.load_settings()
    set_item_active_thread_safe(autoload_tray_icon_item, cnfg.autoload_tray_icon)


@for_user_changes
def fn_save_autoload_tray_icon_setting(widget):
    autoload_tray_icon_bool    = widget.get_active()
    # debug(f'{autoload_tray_icon_setting = }')
    cnfg.autoload_tray_icon    = autoload_tray_icon_bool
    cnfg.save_settings()
    load_autoload_tray_icon_setting()
    # create or remove the symlink 'Toshy_Tray.desktop' in the user's autostart folders
    autostart_manager.set_tray_icon_autostart(autoload_tray_icon_bool, runtime)


def load_start_splash_setting():
    """Sync the "Start Splash" item with the stored preference"""
    cnfg.load_settings()
    set_item_active_thread_safe(start_splash_item, cnfg.start_splash)


@for_user_changes
def fn_save_start_splash_setting(widget):
    """Store the start splash preference (read by the splash's runner at each start)"""
    start_splash_bool       = widget.get_active()
    if start_splash_bool == cnfg.start_splash:
        return
    cnfg.start_splash       = start_splash_bool
    cnfg.save_settings()
    load_start_splash_setting()


def show_autostart_toshy(state):
    """Show 'state' in the "Autostart Toshy" item, without switching anything. Main thread only."""
    handler = fn_toggle_toshy_svcs_autostart if runtime.is_systemd else fn_save_autostart_config_setting
    autostart_toshy_item.handler_block_by_func(handler)
    try:
        autostart_toshy_item.set_active(state)
    finally:
        autostart_toshy_item.handler_unblock_by_func(handler)


def load_autostart_services_state():
    """Systemd only: sync the "Autostart Toshy" item with the units, which another program can
    enable or disable (the installer does both during an update). Runs 'systemctl', so it is for
    the service monitor's thread."""
    switches_before = autostart_toshy_switches
    try:
        state = autostart_manager.are_services_enabled(runtime)
    except OSError as os_err:
        debug(f'Could not read whether the Toshy services are enabled: {os_err}')
        return

    def show_unless_switched():
        # What was read may be out of date once the user has used the item
        if autostart_toshy_switches == switches_before:
            show_autostart_toshy(state)
        return False    # Don't repeat (GLib.idle_add)

    GLib.idle_add(show_unless_switched)


def load_autostart_config_setting():
    """Non-systemd only: sync the "Autostart Toshy" item with the stored preference"""
    cnfg.load_settings()
    show_autostart_toshy(cnfg.autostart_config_nonsystemd)


def fn_save_autostart_config_setting(widget):
    """Non-systemd only: store the preference and create or remove the autostart entry"""
    autostart_config_bool               = widget.get_active()
    cnfg.autostart_config_nonsystemd    = autostart_config_bool
    cnfg.save_settings()
    load_autostart_config_setting()
    # create or remove the symlink 'Toshy_Config_Autostart.desktop' in the user's autostart folders
    autostart_manager.set_config_autostart(autostart_config_bool, runtime)


autostart_submenu_item = Gtk.MenuItem(label="Autostart Options")
autostart_submenu = Gtk.Menu()

# "Autostart Toshy" means the systemd user services on systemd, and the
# config-only process (via an XDG autostart entry) on any other init system
# and on CentOS 7 (see 'is_systemd' in 'runtime_utils.py').
autostart_toshy_item = Gtk.CheckMenuItem(label="Autostart Toshy")
if runtime.is_systemd:
    autostart_toshy_item.set_active(    toshy_svc_sessmon_unit_enabled and 
                                        toshy_svc_config_unit_enabled       )
    autostart_toshy_item.connect("toggled", fn_toggle_toshy_svcs_autostart)
else:
    autostart_toshy_item.set_active(cnfg.autostart_config_nonsystemd)
    autostart_toshy_item.connect("toggled", fn_save_autostart_config_setting)
autostart_submenu.append(autostart_toshy_item)

autoload_tray_icon_item = Gtk.CheckMenuItem(label="Autoload Tray Icon")
autoload_tray_icon_item.set_active(cnfg.autoload_tray_icon)
autoload_tray_icon_item.connect("toggled", fn_save_autoload_tray_icon_setting)
autostart_submenu.append(autoload_tray_icon_item)

# The splash window shown while the keymapper starts: the config service shows it with
# systemd ('scripts/toshy-start-notice.py'), the config-only start without it
# ('scripts/toshy-config-start-notice.py'), so it is offered on both.
start_splash_item = Gtk.CheckMenuItem(label="Start Splash")
start_splash_item.set_active(cnfg.start_splash)
start_splash_item.connect("toggled", fn_save_start_splash_setting)
autostart_submenu.append(start_splash_item)

autostart_submenu_item.set_submenu(autostart_submenu)
main_menu.append(autostart_submenu_item)

###############################################################
# Tray Icon Set submenu (also with the barebones config: only the tray itself uses it)

def load_tray_icon_set_submenu_settings():
    cnfg.load_settings()
    active_item = tray_icon_set_items_dct.get(cnfg.get_tray_icon_set(env_ctx.DESKTOP_ENV))
    if active_item:
        set_item_active_thread_safe(active_item, True)


@for_user_changes
def save_tray_icon_set_setting(menu_item, icon_set):
    if not menu_item.get_active():
        return

    # No-change guard: programmatic updates (startup load, settings monitor
    # echoes) re-fire 'toggled' after cnfg already holds the value.
    if cnfg.get_tray_icon_set(env_ctx.DESKTOP_ENV) == icon_set:
        return

    cnfg.set_tray_icon_set(env_ctx.DESKTOP_ENV, icon_set)
    cnfg.save_settings()
    load_tray_icon_set_submenu_settings()
    update_tray_icon()


tray_icon_set_submenu = Gtk.Menu()
tray_icon_set_submenu_item = Gtk.MenuItem(label='Tray Icon Set')
tray_icon_set_submenu_item.set_submenu(tray_icon_set_submenu)
main_menu.append(tray_icon_set_submenu_item)

tray_icon_set_items_dct = {}
group_tray_icon_set = None
for _icon_set in TRAY_ICON_SETS:
    _icon_set_label = TRAY_ICON_SET_LABELS.get(_icon_set, _icon_set)
    _icon_set_item = Gtk.RadioMenuItem.new_with_label(group_tray_icon_set, _icon_set_label)
    _icon_set_item.connect('toggled', save_tray_icon_set_setting, _icon_set)
    tray_icon_set_submenu.append(_icon_set_item)
    tray_icon_set_items_dct[_icon_set] = _icon_set_item
    if group_tray_icon_set is None:
        group_tray_icon_set = _icon_set_item.get_group()

# Can still be the stored choice, made in the preferences app, and is then shown as such
if env_ctx.DESKTOP_ENV in NO_SYMBOLIC_ICON_DESKTOPS:
    tray_icon_set_items_dct['symbolic'].set_sensitive(False)

# End of Tray Icon Set submenu
###############################################################

remove_tray_icon_item = Gtk.MenuItem(label="Remove Icon from Tray")
remove_tray_icon_item.connect("activate", fn_remove_tray_icon)
main_menu.append(remove_tray_icon_item)

main_menu.show_all()


def main():

    global process_mgr

    process_mgr = ProcessManager(TOSHY_PART, TOSHY_PART_NAME)
    process_mgr.initialize()

    global loop

    def on_settings_changed():
        """Callback for when settings change - update GTK UI."""
        GLib.idle_add(load_tray_icon_set_submenu_settings)
        GLib.idle_add(update_tray_icon)
        GLib.idle_add(load_autoload_tray_icon_setting)
        GLib.idle_add(load_start_splash_setting)
        if not runtime.is_systemd:
            GLib.idle_add(load_autostart_config_setting)
        # The barebones menu does not have these submenus
        if not runtime.barebones_config:
            GLib.idle_add(load_prefs_submenu_settings)
            GLib.idle_add(load_capslock_mode_submenu_settings)
            GLib.idle_add(load_optspec_layout_submenu_settings)
            GLib.idle_add(load_kbtype_submenu_settings)
            GLib.idle_add(load_overlay_submenu_settings)

    def on_service_status_changed(config_status, session_monitor_status):
        """Callback for when service status changes - update tray icon and labels."""
        # Update tray icon based on status
        if config_status == 'Active' and session_monitor_status == 'Active':
            GLib.idle_add(update_tray_icon, 'active')
        elif config_status == 'Inactive' and session_monitor_status == 'Inactive':
            GLib.idle_add(update_tray_icon, 'inactive')
        else:
            GLib.idle_add(update_tray_icon, 'undefined')
        
        # Update menu labels
        config_label = f'       Config: {config_status}'
        sessmon_label = f'     SessMon: {session_monitor_status}'
        GLib.idle_add(lambda: toshy_config_status_item.set_label(config_label))
        GLib.idle_add(lambda: session_monitor_status_item.set_label(sessmon_label))

        # The installer enables the units before it starts the session monitor, its last one, so
        # the report of that start finds them enabled
        load_autostart_services_state()

    settings_monitor = SettingsMonitor(cnfg, on_settings_changed)
    service_monitor = ServiceMonitor(on_service_status_changed)

    if tray_gets_status:
        # Help out the config file user service - only import existing env vars
        env_vars_to_check = [
            "KDE_SESSION_VERSION",
            # "PATH",               # Might be causing problem with venv injection in PATH everywhere
            "XDG_SESSION_TYPE",
            "XDG_SESSION_DESKTOP",
            "XDG_CURRENT_DESKTOP", 
            "DESKTOP_SESSION",
            "DISPLAY",
            "WAYLAND_DISPLAY",
        ]
        
        existing_vars = [var for var in env_vars_to_check if var in os.environ]
        
        if existing_vars:
            cmd_lst = ["systemctl", "--user", "import-environment"] + existing_vars
            subprocess.run(cmd_lst)
        
        service_monitor.start_monitoring()

    settings_monitor.start_monitoring()

    # The icon set may have been changed since the indicator was made
    load_tray_icon_set_submenu_settings()
    update_tray_icon(at_startup=True)

    # load the setting for the autostart tray icon item
    load_autoload_tray_icon_setting()
    load_start_splash_setting()
    # load the setting for the "Autostart Toshy" item (non-systemd only)
    if not runtime.is_systemd:
        load_autostart_config_setting()

    if not runtime.barebones_config:
        # load the settings for the preferences submenu toggle items
        load_prefs_submenu_settings()
        # load the setting for the CapsLock mode radio submenu
        load_capslock_mode_submenu_settings()
        # load the settings for the optspec layout submenu
        load_optspec_layout_submenu_settings()
        # load the settings for the keyboard type submenu
        load_kbtype_submenu_settings()
        # load the setting for the overlay bitmask submenu
        load_overlay_submenu_settings()

    # GUI loop event
    loop = GLib.MainLoop()
    loop.run()
    # Gtk.main()


if __name__ == "__main__":
    # debug("")
    # debug(cnfg)       # prints out the __str__ method of Settings class
    main()

# End of File #
