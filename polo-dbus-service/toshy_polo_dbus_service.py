#!/usr/bin/env python3
__version__ = '20261129'

print("(--) Starting Toshy D-Bus service to read the Polo window information state file...", flush=True)

import os
import sys
import dbus
import time
import signal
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

existing_path = os.environ.get('PYTHONPATH', '')
os.environ['PYTHONPATH'] = f'{parent_folder_path}:{current_folder_path}:{existing_path}'

# local imports now that path is prepped
from toshy_common.env_context import EnvironmentInfo
from toshy_polo_state import (PoloStateReader, state_file_path,
                                ERR_NO_POLO_APP_CLASS, ERR_NO_POLO_WDW_TITLE)

if os.name == 'posix' and os.geteuid() == 0:
    error("This app should not be run as root/superuser.")
    sys.exit(1)

def signal_handler(sig, frame):
    """handle signals like Ctrl+C"""
    if sig in (signal.SIGINT, signal.SIGQUIT, signal.SIGTERM):
        # Perform any cleanup code here before exiting
        # traceback.print_stack(frame)
        debug(f'\nSIGINT or SIGQUIT received. Exiting.\n')
        sys.exit(0)

if platform.system() != 'Windows':
    signal.signal(signal.SIGINT,    signal_handler)
    signal.signal(signal.SIGQUIT,   signal_handler)
    signal.signal(signal.SIGTERM,   signal_handler)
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

DISTRO_ID       = None
DISTRO_VER      = None
VARIANT_ID      = None
SESSION_TYPE    = None
DESKTOP_ENV     = None
DE_MAJ_VER      = None
WINDOW_MGR      = None

def check_environment():
    """Retrieve the current environment from env module"""
    global DISTRO_ID, DISTRO_VER, VARIANT_ID, SESSION_TYPE, DESKTOP_ENV, DE_MAJ_VER, WINDOW_MGR

    env_ctxt_getter     = EnvironmentInfo()
    env_info_dct        = env_ctxt_getter.get_env_info()

    DISTRO_ID           = env_info_dct.get('DISTRO_ID',     'keymissing')
    DISTRO_VER          = env_info_dct.get('DISTRO_VER',    'keymissing')
    VARIANT_ID          = env_info_dct.get('VARIANT_ID',    'keymissing')
    SESSION_TYPE        = env_info_dct.get('SESSION_TYPE',  'keymissing')
    DESKTOP_ENV         = env_info_dct.get('DESKTOP_ENV',   'keymissing')
    DE_MAJ_VER          = env_info_dct.get('DE_MAJ_VER',    'keymissing')
    WINDOW_MGR          = env_info_dct.get('WINDOW_MGR',    'keymissing')


check_environment()


if SESSION_TYPE == 'wayland' and WINDOW_MGR == 'polo':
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

    debug(f"{LOG_PFX}: Answering from state file '{polo_reader.state_path}', "
            f"checked every {CHECK_INTERVAL_SECS}s for changes to log. Runs until stopped.")

    # Log the provider's condition now, and any change of it while no key is pressed
    periodic_check()
    GLib.timeout_add_seconds(CHECK_INTERVAL_SECS, periodic_check)

    # Run the main loop
    # dbus.mainloop.glib.DBusGMainLoop().run()
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()

# End of file #
