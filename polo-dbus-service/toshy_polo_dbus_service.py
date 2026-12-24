#!/usr/bin/env python3
__version__ = '20261224'

print("(--) Starting Toshy D-Bus service to read the Polo window information state file...", flush=True)

import os
import sys
import dbus
import time
import platform
import dbus.service
import dbus.mainloop.glib
import xwaykeyz.lib.logger

from gi.repository import GLib
from dbus.exceptions import DBusException
from xwaykeyz.lib.logger import debug, error

xwaykeyz.lib.logger.VERBOSE = True


# Independent module/script to create a D-Bus window context service in a
# Polo (MATE on Wayland) session. Polo gives its window information protocol
# ('mate_appmenu_manager_v1') only to trusted root-owned programs, so a small
# Toshy provider 'toshy-window-info' started by Polo binds it and publishes the
# focused window in a state file. This service makes no Wayland connection: it
# answers 'GetActiveWindow' from that file (see 'toshy_polo_state.py').

# Add paths to avoid errors like ModuleNotFoundError or ImportError
home_dir            = os.path.expanduser("~")
run_tmp_dir         = os.environ.get('XDG_RUNTIME_DIR') or '/tmp'
parent_folder_path  = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
current_folder_path = os.path.abspath(os.path.dirname(__file__))

sys.path.insert(0, current_folder_path)
sys.path.insert(0, parent_folder_path)

from toshy_common.stdio_fence import harden_stdio
harden_stdio()      # first, before any output: no message can raise UnicodeEncodeError

from toshy_common.pythonpath import prepend_to_pythonpath
prepend_to_pythonpath(parent_folder_path, current_folder_path)

# local imports now that path is prepped
from toshy_common.env_context import detect_environment
from toshy_common.companion_gate import gate_companion, VERDICT_START
from toshy_common.companion_stop import CompanionStop
from toshy_polo_state import (PoloStateReader, state_file_path,
                                ERR_NO_POLO_APP_CLASS, ERR_NO_POLO_WDW_TITLE)

if os.name == 'posix' and os.geteuid() == 0:
    error("This app should not be run as root/superuser.")
    sys.exit(1)

# The loop main() runs. From main() on, SIGINT, SIGQUIT and SIGTERM queue a quit on it (before
# that they exit at once), and the service exits after it has returned.
companion_stop = CompanionStop(GLib, debug)

if platform.system() != 'Windows':
    companion_stop.install()
else:
    error(f'This is only meant to run on Linux. Exiting...')
    sys.exit(1)

# Set the process name now that we know we are on Linux
with open('/proc/self/comm', 'w') as f:
    f.write('toshy-polo-dbus')


sep_reps        = 80
sep_char        = '='
separator       = sep_char * sep_reps

LOG_PFX = 'TOSHY_POLO_DBUS_SVC'

# Start where the window manager is 'polo' in a Wayland session. A session that cannot be told
# yet (no session type resolved, or a MATE desktop, or none, without an identified window
# manager) exits with the companion gate's "too early" status, and systemd starts the service
# again.
start_verdict, env_ctx = gate_companion('polo', detect_environment, debug, LOG_PFX)


if start_verdict.kind == VERDICT_START:
    pass
else:
    debug(f'{LOG_PFX}: Not a Polo environment. Exiting.')
    time.sleep(2)
    sys.exit(0)


TOSHY_POLO_DBUS_SVC_PATH        = '/org/toshy/Polo'
TOSHY_POLO_DBUS_SVC_IFACE       = 'org.toshy.Polo'

CHECK_INTERVAL_SECS             = 2     # diagnostic check of the state file in the main loop

polo_reader = PoloStateReader(state_file_path(), LOG_PFX, debug, error)

PLACEHOLDER_ANSWER              = {'app_id': ERR_NO_POLO_APP_CLASS, 'title': ERR_NO_POLO_WDW_TITLE}
logged_failure_kinds            = set()


def safe_active_window():
    """The reader's answer, or the placeholders if the reader fails in a way it does not
    handle itself: nothing may raise out to D-Bus (the keymapper would turn remapping off)
    or to the GLib timer (which would stop). Each kind of failure is logged once."""
    try:
        return polo_reader.get_active_window()
    except Exception as reader_err:
        failure_kind = type(reader_err).__name__
        if failure_kind not in logged_failure_kinds:
            logged_failure_kinds.add(failure_kind)
            error(f"{LOG_PFX}: Unexpected '{failure_kind}' while reading state file "
                    f"'{polo_reader.state_path}': {reader_err}. Answering with placeholders.")
        return dict(PLACEHOLDER_ANSWER,
                    problem=f"Unexpected '{failure_kind}' in the Toshy Polo D-Bus service while "
                            f"reading state file '{polo_reader.state_path}': {reader_err}")


def periodic_check():
    """GLib timer callback: logs changes even while no key is pressed."""
    safe_active_window()
    return True     # keep calling


class DBUS_Object(dbus.service.Object):
    """Class to handle D-Bus interactions"""
    def __init__(self, session_bus, object_path, interface_name):
        super().__init__(session_bus, object_path)
        self.interface_name     = interface_name
        self.dbus_svc_bus_name  = dbus.service.BusName(interface_name, bus=session_bus)

    @dbus.service.method(TOSHY_POLO_DBUS_SVC_IFACE, out_signature='a{sv}')
    def GetActiveWindow(self):
        # debug(f'{LOG_PFX}: GetActiveWindow() called...')
        return safe_active_window()


def main():
    companion_stop.defer_to_loop()     # a signal from here on queues the quit
    # Initialize the D-Bus main loop
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)

    # Connect to the session bus
    session_bus = dbus.SessionBus()

    # Create the DBUS_Object
    try:
        DBUS_Object(session_bus, TOSHY_POLO_DBUS_SVC_PATH, TOSHY_POLO_DBUS_SVC_IFACE)
    except DBusException as dbus_error:
        error(f"{LOG_PFX}: Error occurred while creating D-Bus service object:\n\t{dbus_error}")
        sys.exit(1)

    # A stop asked for during start-up ends it here, with its status
    if companion_stop.stop_requested() is not None:
        return companion_stop.stop_requested()

    debug(f"{LOG_PFX}: Answering from state file '{polo_reader.state_path}', "
            f"checked every {CHECK_INTERVAL_SECS}s for changes to log. Runs until stopped.")

    # Log the provider's condition now, and any change of it while no key is pressed
    periodic_check()
    GLib.timeout_add_seconds(CHECK_INTERVAL_SECS, periodic_check)

    # Run the main loop until a stop is asked for
    # dbus.mainloop.glib.DBusGMainLoop().run()
    return companion_stop.run()


if __name__ == "__main__":
    sys.exit(main())

# End of file #
