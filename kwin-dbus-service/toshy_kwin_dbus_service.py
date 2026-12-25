#!/usr/bin/env python3
__version__ = '20261225'

print("(--) Starting Toshy D-Bus service to receive updates from KWin script...", flush=True)

import os
import sys
import dbus
import time
# import shutil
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
from toshy_common.companion_stop import CompanionStop
from toshy_kwin_bus_name import BusNameOwner
from toshy_kwin_setup_child import SetupChild
from toshy_kwin_script_loader import KWinScriptLoader, shipped_script_path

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
# (The script is not installed there: main() below has KWin load it by path.)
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

KWIN_SCRIPT_SETUP_PATH          = os.path.join(current_folder_path, 'toshy_kwin_script_setup.py')


def service_log(level: 'str', text: 'str') -> None:
    print(f'({level}) {LOG_PFX}: {text}', flush=True)


class DBUS_Object(dbus.service.Object):
    """Class to handle D-Bus interactions"""
    def __init__(self, session_bus, object_path, interface_name):
        super().__init__(session_bus, object_path)
        self.interface_name     = interface_name
        self.on_report          = None      # called after each NotifyActiveWindow
        self.forget_window()

    def forget_window(self):
        """Hold no window, as before the first report"""
        self.has_window         = False
        self.caption            = "NO_DATA"
        self.resource_class     = "NO_DATA"
        self.resource_name      = "NO_DATA"

    @dbus.service.method(TOSHY_KWIN_DBUS_SVC_IFACE, in_signature='sss')
    def NotifyActiveWindow(self, caption, resource_class, resource_name):
        # debug(f'{LOG_PFX}: NotifyActiveWindow() called...')
        self.caption            = str(caption)
        self.resource_class     = str(resource_class)
        self.resource_name      = str(resource_name)
        self.has_window         = True
        # debug(f'{LOG_PFX}: Active window attributes:'
        #         f"\n\t caption        = '{self.caption}'"
        #         f"\n\t resource_class = '{self.resource_class}'"
        #         f"\n\t resource_name  = '{self.resource_name}'"
        # )
        if self.on_report is not None:
            self.on_report()

    @dbus.service.method(TOSHY_KWIN_DBUS_SVC_IFACE, out_signature='a{sv}')
    def GetActiveWindow(self):
        # debug(f'{LOG_PFX}: GetActiveWindow() called...')
        # The keymapper (xwaykeyz, Wl_KWin_WindowContext) and 'toshy-kwin-script-kickstart.sh'
        # rely on the name 'has_window' and on its being a boolean; the keymapper logs an error
        # when it is missing. False: no window reported since this service started or KWin
        # restarted, and the three strings are placeholders. True: a window was reported since
        # then, not that the KWin script is still running.
        return {    'caption':          self.caption,
                    'resource_class':   self.resource_class,
                    'resource_name':    self.resource_name,
                    'has_window':       self.has_window }


def main():
    companion_stop.defer_to_loop()     # a signal from here on queues the quit
    # Initialize the D-Bus main loop
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)

    # Connect to the session bus
    session_bus = dbus.SessionBus()

    # Create the DBUS_Object (its bus name is asked for below)
    try:
        service_object = DBUS_Object(session_bus, TOSHY_KWIN_DBUS_SVC_PATH,
                                        TOSHY_KWIN_DBUS_SVC_IFACE)
    except DBusException as dbus_error:
        error(f"{LOG_PFX}: Error occurred while creating D-Bus service object:\n\t{dbus_error}")
        sys.exit(1)

    # A stop asked for during start-up ends it here, with its status
    if companion_stop.stop_requested() is not None:
        return companion_stop.stop_requested()

    # Once this instance owns the bus name, KWin loads the shipped script by path, and again
    # after each restart of KWin. When that brings no window report, the script setup runs once,
    # as this instance's child. All of it happens in callbacks of the loop; none may block.
    def run_script_setup(reason):
        if companion_stop.stop_requested() is None:
            setup_child.start()

    script_loader = KWinScriptLoader(session_bus, GLib, shipped_script_path(parent_folder_path),
                                        log=service_log, on_give_up=run_script_setup,
                                        clock=time.monotonic,
                                        on_kwin_changed=service_object.forget_window)
    setup_child = SetupChild(KWIN_SCRIPT_SETUP_PATH, log=service_log,
                                child_watch=lambda pid, callback: GLib.child_watch_add(
                                    GLib.PRIORITY_DEFAULT, pid, callback))
    name_owner = BusNameOwner(session_bus, TOSHY_KWIN_DBUS_SVC_IFACE,
                                on_owned=script_loader.begin, log=service_log,
                                clock=time.monotonic)
    service_object.on_report = script_loader.report_arrived

    # Every way out from here ends the setup if it still runs
    try:
        try:
            if not name_owner.request():
                return 1
        except DBusException as dbus_error:
            error(f"{LOG_PFX}: Error occurred while asking for the bus name "
                    f"'{TOSHY_KWIN_DBUS_SVC_IFACE}':\n\t{dbus_error}")
            return 1
        if not name_owner.owned:
            GLib.timeout_add_seconds(1, name_owner.queue_tick)

        # Run the main loop until a stop is asked for (at once when one was asked for already)
        # dbus.mainloop.glib.DBusGMainLoop().run()
        return companion_stop.run()
    finally:
        script_loader.stop()
        setup_child.stop()


if __name__ == "__main__":
    sys.exit(main())

# End of file #
