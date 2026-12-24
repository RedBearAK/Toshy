#!/usr/bin/env python3
__version__ = '20261223'

print("(--) Starting Toshy D-Bus service to receive updates from KWin script...", flush=True)

import os
import sys
import dbus
import time
# import shutil
import signal
# import zipfile
import platform
# import subprocess
import dbus.service
import dbus.mainloop.glib
import xwaykeyz.lib.logger

from gi.repository import GLib
from dbus.exceptions import DBusException
from subprocess import DEVNULL
from xwaykeyz.lib.logger import debug, error

xwaykeyz.lib.logger.VERBOSE = True


# Independent module/script to create a D-Bus window context
# service in a KDE Plasma environment, which will be notified
# of window focus changes by the Toshy KWin script

# Add paths to avoid errors like ModuleNotFoundError or ImportError
home_dir            = os.path.expanduser("~")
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
    f.write('toshy-kwin-dbus')


sep_reps        = 80
sep_char        = '='
separator       = sep_char * sep_reps

LOG_PFX = 'TOSHY_KWIN_DBUS_SVC'

# Start where the window manager is 'kwin_wayland' in a Wayland session. A session that cannot
# be told yet (no session type resolved, or a KDE or LXQt desktop, or none, without an identified
# window manager) exits with the companion gate's "too early" status, and systemd starts the
# service again.
start_verdict, env_ctx = gate_companion('kwin', detect_environment, debug, LOG_PFX)


# Adding 'lxqt' as a possible desktop environment where 'kwin_wayland' might be used.
# TODO: Add a way to auto-install the KWin script in LXQt? Or will it already auto-install?
# if env_ctx.SESSION_TYPE == 'wayland' and env_ctx.DESKTOP_ENV in ['kde', 'plasma', 'lxqt']:

# Switching to looking for 'kwin_wayland' as window manager, instead of desktop environment.
# This way we shouldn't have to care what the DE is, only if they are using 'kwin_wayland'.
if start_verdict.kind == VERDICT_START:
    pass
else:
    debug(f'{LOG_PFX}: Not a kwin_wayland environment. Exiting.')
    time.sleep(2)
    sys.exit(0)


# debug("")
# debug(  f'Toshy KWin D-Bus service script sees this environment:'
#         f'\n\t{env_ctx.DISTRO_ID        = }'
#         f'\n\t{env_ctx.DISTRO_VER       = }'
#         f'\n\t{env_ctx.VARIANT_ID       = }'
#         f'\n\t{env_ctx.SESSION_TYPE     = }'
#         f'\n\t{env_ctx.DESKTOP_ENV      = }'
#         f'\n\t{env_ctx.DE_MAJ_VER       = }'
#         f'\n\t{env_ctx.WINDOW_MGR       = }\n', ctx="CG")


# Rename the D-Bus object/path more specifically for Plasma (there are others, like Wlroots)
TOSHY_KWIN_DBUS_SVC_PATH        = '/org/toshy/Plasma'
TOSHY_KWIN_DBUS_SVC_IFACE       = 'org.toshy.Plasma'


class DBUS_Object(dbus.service.Object):
    """Class to handle D-Bus interactions"""
    def __init__(self, session_bus, object_path, interface_name):
        super().__init__(session_bus, object_path)
        self.interface_name     = interface_name
        self.dbus_svc_bus_name  = dbus.service.BusName(interface_name, bus=session_bus)
        self.caption            = "NO_DATA"
        self.resource_class     = "NO_DATA"
        self.resource_name      = "NO_DATA"

    @dbus.service.method(TOSHY_KWIN_DBUS_SVC_IFACE, in_signature='sss')
    def NotifyActiveWindow(self, caption, resource_class, resource_name):
        # debug(f'{LOG_PFX}: NotifyActiveWindow() called...')
        self.caption            = str(caption)
        self.resource_class     = str(resource_class)
        self.resource_name      = str(resource_name)
        # debug(f'{LOG_PFX}: Active window attributes:'
        #         f"\n\t caption        = '{self.caption}'"
        #         f"\n\t resource_class = '{self.resource_class}'"
        #         f"\n\t resource_name  = '{self.resource_name}'"
        # )

    @dbus.service.method(TOSHY_KWIN_DBUS_SVC_IFACE, out_signature='a{sv}')
    def GetActiveWindow(self):
        # debug(f'{LOG_PFX}: GetActiveWindow() called...')
        return {    'caption':          self.caption,
                    'resource_class':   self.resource_class,
                    'resource_name':    self.resource_name }


def main():
    # Initialize the D-Bus main loop
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)

    # Connect to the session bus
    session_bus = dbus.SessionBus()

    # Create the DBUS_Object
    try:
        DBUS_Object(session_bus, TOSHY_KWIN_DBUS_SVC_PATH, TOSHY_KWIN_DBUS_SVC_IFACE)
    except DBusException as dbus_error:
        error(f"{LOG_PFX}: Error occurred while creating D-Bus service object:\n\t{dbus_error}")
        sys.exit(1)

    # Run the main loop
    # dbus.mainloop.glib.DBusGMainLoop().run()
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()

# End of file #
