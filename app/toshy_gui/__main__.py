#!/usr/bin/env python3
"""
Entry point for python -m toshy_gui

Usage:
    python -m toshy_gui           # Run GTK-4 version (default), or tkinter if GTK-4 is missing
    python -m toshy_gui --gtk4    # Run GTK-4 version
    python -m toshy_gui --tk      # Run tkinter version

Without '--gtk4': if the toolkit that is needed is missing, it says so and ends with status 1.
"""

import os
import sys
import argparse
from toshy_common.stdio_fence import harden_stdio
harden_stdio()      # first, before any output: no message can raise UnicodeEncodeError
from toshy_common.logger import debug


def missing_gtk4_part():
    """What the GTK-4 version needs and this system does not have, as text, or None. It loads
    nothing of GTK, because 'main_gtk4.py' has settings to make before that."""
    try:
        import gi
        gi.require_version('Gtk', '4.0')
        gi.require_version('Adw', '1')
    except (ImportError, ValueError) as missing_err:
        return str(missing_err)
    return None


def missing_tkinter_part():
    """The same for the tkinter version. Its theme ('sv_ttk') and Pillow are not asked about: it
    also opens without them."""
    try:
        import tkinter      # noqa: F401 (and with it '_tkinter' and the Tk libraries)
    except ImportError as missing_err:
        return str(missing_err)
    return None


def exit_without_toolkit(message):
    """Say why the app cannot open, in the terminal and as a notification (the app is mostly
    started from a menu or the tray icon, where nobody sees the terminal output), and end."""
    print(message, file=sys.stderr, flush=True)
    from toshy_common.notification_manager import NotificationManager
    try:
        ntfy = NotificationManager('toshy_app_icon_rainbow', title='Toshy Alert (GUI)')
        ntfy.send_notification(message, urgency='critical')
    except OSError as ntfy_err:
        print(f"Could not show this as a notification: {ntfy_err}", file=sys.stderr)
    sys.exit(1)


def restart_with_tkinter(verbose):
    """Replace this process with the tkinter version. A new command line, not just another import:
    'process_manager.py' tells by '--tk' which version a running process is."""
    new_args = [sys.executable, '-m', 'toshy_gui', '--tk'] + (['--verbose'] if verbose else [])
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, new_args)


def main():
    # The two options in the epilog are taken out by 'toshy_run_app' in 'toshy-app-start.sh'
    parser = argparse.ArgumentParser(
        prog='toshy-gui', description='Toshy Preferences GUI',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="options of the 'toshy-gui' command:\n"
               "  --background  Start apart from this terminal, which can then be closed. This is\n"
               "                what happens in a terminal window.\n"
               "  --foreground  Stay in the terminal, with the messages here. Ctrl+C or closing the\n"
               "                terminal ends the app.")
    parser.add_argument('--gtk4', action='store_true',
                        help='Run GTK-4 version instead of tkinter')
    parser.add_argument('--tk', action='store_true',
                        help='Run tkinter version instead of GTK-4')
    parser.add_argument('--verbose', action='store_true',
                        help='Enable verbose logging')
    
    args = parser.parse_args()
    
    if args.verbose:
        import toshy_common.logger
        toshy_common.logger.VERBOSE = True
    
    if True is False: pass
    elif args.gtk4:
        debug("Launching GTK-4 version...")
        from .main_gtk4 import main as gtk4_main
        gtk4_main()
    elif args.tk:
        missing_part = missing_tkinter_part()
        if missing_part is not None:
            exit_without_toolkit(
                "The tkinter version of the Toshy Preferences app cannot open, because Python's "
                f"tkinter is missing: {missing_part}\n"
                "Install your distro's tkinter package for Python, then start the app again.\n"
                "Until then, 'toshy-terminal-menu' has most of Toshy's settings, in the terminal.")
        debug("Launching tkinter version...")
        from .main_tkinter import main as tkinter_main
        tkinter_main()
    else:
        missing_part = missing_gtk4_part()
        if missing_part is not None:
            missing_tk_part = missing_tkinter_part()
            if missing_tk_part is not None:
                exit_without_toolkit(
                    "The Toshy Preferences app cannot open. It needs GTK 4 with libadwaita, or "
                    "Python's tkinter, and neither can be used here.\n"
                    f"GTK 4 or libadwaita: {missing_part}\n"
                    f"tkinter: {missing_tk_part}\n"
                    "Install your distro's packages for one of them, then start the app again.\n"
                    "Until then, 'toshy-terminal-menu' has most of Toshy's settings, in the terminal.")
            print(f"The GTK-4 version of the preferences app cannot run here: {missing_part}\n"
                    "Opening the tkinter version instead.", file=sys.stderr)
            restart_with_tkinter(args.verbose)
        debug("Launching GTK-4 version...")
        from .main_gtk4 import main as gtk4_main
        gtk4_main()


if __name__ == "__main__":
    main()

# End of file #
