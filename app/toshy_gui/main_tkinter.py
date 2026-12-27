#!/usr/bin/env python3
# -*- coding: utf-8 -*-
__version__ = '20261226'

# Preferences app for Toshy, using tkinter GUI and "Sun Valley" theme. The window is in 'gui_tk'.
# Importing this file opens no window and reads no settings; that starts in main().
TOSHY_PART      = 'gui'   # CUSTOMIZE TO SPECIFIC TOSHY COMPONENT! (gui, tray, config)
TOSHY_PART_NAME = 'Toshy Preferences app'  # pretty name to print out
APP_VERSION     = __version__

import os
import sys
import shutil
import subprocess

from toshy_common.stdio_fence import harden_stdio
harden_stdio()      # first, before any output: no message can raise UnicodeEncodeError

ICON_ACTIVE     = 'toshy_app_icon_rainbow'
ICON_INVERSE    = 'toshy_app_icon_rainbow_inverse'
ICON_GRAYSCALE  = 'toshy_app_icon_rainbow_inverse_grayscale'

# What the user services need to know about the session
SESSION_ENV_VARS = (
    'KDE_SESSION_VERSION',
    # 'PATH',               # Might be causing problem with venv injection in PATH everywhere
    'XDG_SESSION_TYPE',
    'XDG_SESSION_DESKTOP',
    'XDG_CURRENT_DESKTOP',
    'DESKTOP_SESSION',
    'DISPLAY',
    'WAYLAND_DISPLAY',
)


def import_session_environment():
    """Help out the config file user service - only import existing env vars"""
    existing_vars = [var for var in SESSION_ENV_VARS if var in os.environ]
    if existing_vars:
        subprocess.run(['systemctl', '--user', 'import-environment'] + existing_vars)


def main():
    # Initialize Toshy runtime before other imports
    from toshy_common.runtime_utils import initialize_toshy_runtime
    runtime = initialize_toshy_runtime()

    from toshy_common import logger
    from toshy_common.env_context import detect_environment
    from toshy_common.monitoring import ServiceMonitor, SettingsMonitor
    from toshy_common.notification_manager import NotificationManager
    from toshy_common.process_manager import ProcessManager
    from toshy_common.service_manager import ServiceManager
    from toshy_common.settings_class import Settings
    from toshy_gui.gui_tk.tk_window import PreferencesWindow

    logger.FLUSH        = True
    logger.VERBOSE      = '--verbose' in sys.argv

    process_mgr = ProcessManager(TOSHY_PART, TOSHY_PART_NAME)
    process_mgr.initialize()

    cnfg = Settings(runtime.config_dir)
    cnfg.watch_database()
    logger.debug(cnfg)      # prints out the __str__ method of Settings class

    ntfy = NotificationManager(ICON_ACTIVE, title='Toshy Alert (GUI)')
    service_manager = ServiceManager(ntfy, ICON_ACTIVE, ICON_INVERSE, ICON_GRAYSCALE)
    window = PreferencesWindow(cnfg, runtime, service_manager, ntfy,
                                detect_environment().DESKTOP_ENV, APP_VERSION)

    # The monitors call from their own threads
    settings_monitor = SettingsMonitor(
        cnfg, lambda: window.in_main_thread(window.show_settings))
    service_monitor = ServiceMonitor(window.on_service_report)

    if runtime.is_systemd and shutil.which('systemctl'):
        import_session_environment()
        service_monitor.start_monitoring()
    settings_monitor.start_monitoring()

    window.run()


if __name__ == '__main__':
    main()

# End of file #
