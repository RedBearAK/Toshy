#!/usr/bin/env python3
"""
Entry point for python -m toshy_gui

Usage:
    python -m toshy_gui           # Run GTK-4 version (default), or tkinter if GTK-4 is missing
    python -m toshy_gui --gtk4    # Run GTK-4 version
    python -m toshy_gui --tk      # Run tkinter version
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


def restart_with_tkinter(verbose):
    """Replace this process with the tkinter version. A new command line, not just another import:
    'process_manager.py' tells by '--tk' which version a running process is."""
    new_args = [sys.executable, '-m', 'toshy_gui', '--tk'] + (['--verbose'] if verbose else [])
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, new_args)


def main():
    parser = argparse.ArgumentParser(description='Toshy Preferences GUI')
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
        debug("Launching tkinter version...")
        from .main_tkinter import main as tkinter_main
        tkinter_main()
    else:
        missing_part = missing_gtk4_part()
        if missing_part is not None:
            print(f"The GTK-4 version of the preferences app cannot run here: {missing_part}\n"
                    "Opening the older tkinter version instead.", file=sys.stderr)
            restart_with_tkinter(args.verbose)
        debug("Launching GTK-4 version...")
        from .main_gtk4 import main as gtk4_main
        gtk4_main()


if __name__ == "__main__":
    main()

# End of file #
