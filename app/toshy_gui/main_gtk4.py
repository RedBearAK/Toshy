#!/usr/bin/env python3
# -*- coding: utf-8 -*-
__version__ = '20261228'

# Preferences app for Toshy, using GTK-4 and Adwaita
TOSHY_PART      = 'gui-gtk4'  # Different from tkinter version to avoid lockfile conflicts
TOSHY_PART_NAME = 'Toshy Preferences app (GTK-4)'
APP_VERSION     = __version__

# Basic imports for accessibility check
import os
import subprocess

from toshy_common.stdio_fence import harden_stdio
harden_stdio()      # first, before any output: no message can raise UnicodeEncodeError

gtk4_config = os.path.expanduser("~/.config/gtk-4.0/settings.ini")
if os.path.exists(gtk4_config):
    try:
        with open(gtk4_config, 'r') as f:
            content = f.read()
            if 'gtk-modules=' in content:
                print()
                print("The 'gtk-modules' key in ~/.config/gtk-4.0/settings.ini causes a GTK warning.")
                print("To prevent the warning, comment out or delete that line in 'settings.ini'.")
                print()
    except:
        pass

# Check for accessibility support before importing GTK (to suppress a warning)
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


# Suppress an innocuous warning in the terminal about a11y support
if not is_a11y_available():
    os.environ['GTK_A11Y'] = 'none'


# GTK-4 imports
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, GLib


# Suppress GTK warnings about config file issues
def null_log_handler(domain, level, message, user_data):
    # Suppress specific annoying warnings that are config-related
    if any(phrase in message for phrase in [
        "Unknown key gtk-modules",
        "gtk-application-prefer-dark-theme with libadwaita is unsupported"
    ]):
        return  # Suppress these
    # Let other messages through (optional - remove this to suppress all)
    print(f"({domain}): {message}")


# Install the log handler for GTK and Adwaita domains, to suppress 
# unimportant terminal warnings ('gtk-modules' can't be suppressed)
GLib.log_set_handler("Gtk", GLib.LogLevelFlags.LEVEL_WARNING, null_log_handler, None)
GLib.log_set_handler("Adwaita", GLib.LogLevelFlags.LEVEL_WARNING, null_log_handler, None)

# Initialize Toshy runtime before other imports
from toshy_common.runtime_utils import initialize_toshy_runtime
runtime = initialize_toshy_runtime()

# Business logic imports (unchanged from tkinter version)
from toshy_common import logger
from toshy_common.logger import *
from toshy_common.env_context import detect_environment
from toshy_common.settings_class import Settings
from toshy_common.notification_manager import NotificationManager
from toshy_common.process_manager import ProcessManager
from toshy_common.service_manager import ServiceManager
from toshy_common.monitoring import SettingsMonitor, ServiceMonitor
from toshy_common.window_icon import set_window_icon

# Local GUI components
from toshy_gui.gui.app_css import apply_app_css
from toshy_gui.gui.tools_panel import ToolsPanel
from toshy_gui.gui.bottom_panel_gtk4 import BottomPanel
from toshy_gui.gui.service_panel_gtk4 import ServicePanel
from toshy_gui.gui.settings_panel_gtk4 import SettingsPanel

# Vertical layout tuning knobs (single source of truth for section gaps).
# Individual panels must NOT set their own top/bottom margins; the main_box
# spacing below is the only thing separating the panel sections vertically.
SECTION_SPACING = 16    # Vertical gap (px) between panel sections in the main window
WINDOW_MARGIN   = 20    # Outer margin (px) around all content in the main window
# Window height: the content's natural height, at least WINDOW_MIN_CONTENT_HEIGHT (the
# old default size), and at most the shortest monitor's height less SCREEN_HEIGHT_ALLOWANCE
# (title bar, panels); beyond that the content scrolls.
WINDOW_MIN_CONTENT_HEIGHT   = 650
SCREEN_HEIGHT_ALLOWANCE     = 160
SCREEN_HEIGHT_FLOOR         = 300

# Make process manager global
process_mgr = None

logger.FLUSH        = True
logger.VERBOSE      = False


class ToshyPreferencesWindow(Gtk.ApplicationWindow):
    """Main preferences window for Toshy (GTK-4 version)"""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        # Window properties
        self.set_title("Toshy Preferences")
        # The width as before; the height follows the content, capped by the screen
        # (see setup_ui).
        self.set_default_size(900, -1)
        # self.set_resizable(True)

        # Set up the window icon (on Wayland it comes from the desktop entry)
        try:
            set_window_icon(self, "toshy_app_icon_rainbow")
        except Exception:
            debug("Could not set window icon")

        # Set up business logic (same as tkinter version)
        self.setup_business_logic()

        # Create main content
        self.setup_ui()

        # Apply the centralized application stylesheet once the window has
        # a display. Panels no longer install their own CSS providers.
        self.connect('realize', self.on_realize)

        # Connect window close signal to cleanup
        self.connect('close-request', self.on_close_request)

    def on_realize(self, widget):
        """Apply the app-wide CSS now that a display is available"""
        apply_app_css(self.get_display())

    def setup_business_logic(self):
        """Set up the same business logic as tkinter version"""
        # Settings
        self.cnfg = Settings(runtime.config_dir)
        self.cnfg.watch_database()

        # Notification manager
        self.ntfy = NotificationManager("toshy_app_icon_rainbow", title='Toshy Alert (GTK-4)')

        # Service manager
        self.service_manager = ServiceManager(self.ntfy, "toshy_app_icon_rainbow", "toshy_tray_inactive_color",
                                                "toshy_tray_undefined_color")

        # First, create service panel
        self.service_panel = ServicePanel(runtime, self.service_manager, self)

        # After creating service panel, create settings panel
        self.settings_panel = SettingsPanel(self.cnfg, runtime, self)

        # After creating settings panel, create tools panel
        self.tools_panel = ToolsPanel(self.cnfg, self.ntfy, env_ctx.DESKTOP_ENV, runtime, self.service_manager, self)

        # After creating settings panel, create bottom panel
        self.bottom_panel = BottomPanel(self.cnfg, env_ctx.DESKTOP_ENV, self)

    def setup_ui(self):
        """Set up the user interface"""
        # Main container with some padding.
        # NOTE: This spacing value and the window margins below are the single
        # source of truth for vertical gaps between the panel sections. The
        # individual panels must not add their own top/bottom margins.
        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SECTION_SPACING)
        main_box.set_margin_top(WINDOW_MARGIN)
        main_box.set_margin_bottom(WINDOW_MARGIN)
        main_box.set_margin_start(WINDOW_MARGIN)
        main_box.set_margin_end(WINDOW_MARGIN)

        # Service panel (replaces top section)
        main_box.append(self.service_panel)

        # # Middle section for settings
        # middle_section = self.create_middle_section()
        # main_box.append(middle_section)

        main_box.append(self.settings_panel)

        main_box.append(self.tools_panel)

        # Bottom section for version info and theme control.
        # The panel itself absorbs any extra vertical space and pins its
        # content to the bottom edge, replacing the old vexpand spacer
        # widget (which added an extra `spacing` gap to the minimum height).
        self.bottom_panel.set_vexpand(True)
        self.bottom_panel.set_valign(Gtk.Align.END)
        main_box.append(self.bottom_panel)

        # The content scrolls vertically when the screen is shorter than its natural height:
        # the scroller asks for the content's natural height up to the cap, so the window
        # never asks for more height than the shortest monitor has.
        height_cap = self.screen_height_cap()
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        if height_cap > 0:
            scroller.set_max_content_height(height_cap)
            scroller.set_min_content_height(min(WINDOW_MIN_CONTENT_HEIGHT, height_cap))
        else:
            scroller.set_min_content_height(WINDOW_MIN_CONTENT_HEIGHT)
        scroller.set_child(main_box)
        self.set_child(scroller)

    def screen_height_cap(self):
        """The most height the content may ask for: the shortest monitor's height less
        SCREEN_HEIGHT_ALLOWANCE (at least SCREEN_HEIGHT_FLOOR), or -1 when no monitor is
        known. The shortest, because on Wayland the window's monitor is known only once it
        is shown."""
        heights = []
        try:
            monitors = self.get_display().get_monitors()
            for index in range(monitors.get_n_items()):
                height = monitors.get_item(index).get_geometry().height
                if isinstance(height, int) and height > 0:
                    heights.append(height)
        except Exception as monitor_err:     # no display or monitor data: no cap
            debug(f"Monitor heights could not be read: {monitor_err}")
            return -1
        if not heights:
            return -1
        return max(SCREEN_HEIGHT_FLOOR, min(heights) - SCREEN_HEIGHT_ALLOWANCE)

    def create_middle_section(self):
        """Create the middle section for settings"""
        return self.settings_panel

    def update_service_status(self, config_status, session_status):
        """Update service status labels (called by monitoring)"""
        self.service_panel.update_service_status(config_status, session_status)

    def on_close_request(self, window):
        """Handle window close request"""
        debug("GTK-4 window closing")
        return False  # Allow the window to close


class ToshyPreferencesApp(Adw.Application):
    """Main application class for Toshy Preferences"""

    def __init__(self):
        super().__init__(application_id='app.toshy.preferences')

        # Set application name (fixes menu bar showing "Python")
        self.set_resource_base_path('/io/github/toshy/preferences')

        # Set up proper theming - follow system preference by default
        style_manager = Adw.StyleManager.get_default()
        style_manager.set_color_scheme(Adw.ColorScheme.DEFAULT)  # Follow system

        self.window = None
        self.settings_monitor = None
        self.service_monitor = None

    def do_activate(self):
        """Called when the application is activated"""
        if not self.window:
            self.window = ToshyPreferencesWindow(application=self)
            self.setup_monitoring()
        self.window.present()

    def setup_monitoring(self):
        """Set up settings and service monitoring (same as tkinter version)"""
        def on_settings_changed():
            """Callback for when settings change"""
            debug("GTK-4: Settings changed - updating controls") 
            GLib.idle_add(self.window.settings_panel.load_settings)
            GLib.idle_add(self.window.tools_panel.load_settings)
            GLib.idle_add(self.window.bottom_panel.update_theme)
            GLib.idle_add(self.window.bottom_panel.update_tray_icon_set)

        def on_service_status_changed(config_status, session_status):
            """Callback for when service status changes"""
            debug(f"GTK-4: Service status changed - Config: {config_status}, Session: {session_status}")
            # Update the window's status labels
            GLib.idle_add(self.window.update_service_status, config_status, session_status)
            self.window.tools_panel.read_autostart_services_state()

        # Create monitors (same as tkinter version)
        self.settings_monitor = SettingsMonitor(self.window.cnfg, on_settings_changed)
        self.service_monitor = ServiceMonitor(on_service_status_changed)

        # Start monitoring if systemd is available
        if runtime.is_systemd:
            import shutil
            if shutil.which('systemctl'):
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
                
                self.service_monitor.start_monitoring()
                debug("GTK-4: Service monitoring started")

        self.settings_monitor.start_monitoring()
        debug("GTK-4: Settings monitoring started")


def main():
    """Main entry point for GTK-4 version"""
    global process_mgr
    global env_ctx

    env_ctx                     = detect_environment()

    debug("Starting Toshy Preferences (GTK-4 version)")

    # Initialize process management
    process_mgr = ProcessManager(TOSHY_PART, TOSHY_PART_NAME)
    process_mgr.initialize()

    # Set application name for better menu bar display
    import sys
    if len(sys.argv) > 0:
        sys.argv[0] = "Toshy Preferences"

    # Create and run the application
    app = ToshyPreferencesApp()

    # Set application name/title for desktop integration
    app.set_resource_base_path(None)  # Clear the resource path if it causes issues

    return app.run()


if __name__ == "__main__":
    main()

# End of file #
